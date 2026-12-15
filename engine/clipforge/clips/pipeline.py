"""Cadena de trabajos de la fase 2.

source_import (net) → transcribe (gpu) → analyze (cpu) → rank (gpu, IA local)
→ render (cpu) → inspect (cpu + gpu si hay Qwen3-VL) → listo | corregir (máx. 2) | descartar

Todo lo pesado corre en hilos (asyncio.to_thread) para no congelar la API.
"""

from __future__ import annotations

import asyncio
import re
import logging
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from ..audit import record
from ..jobs.worker import PermanentError
from ..state import AppState
from ..storage.models import Campaign, Clip, SourceVideo, StyleGene
from . import ff, inspector, platform, render, scoring, signals, sources
from .llm import LocalAI
from .templates import get_template
from .transcribe import Transcriber, Transcript, WhisperTranscriber, cached_transcribe

log = logging.getLogger("clipforge.pipeline")


def styled_template(template_id: str, genes: dict | None, rules: dict | None):
    """Plantilla + genes de estilo elegidos + reglas del brief (el brief manda)."""
    from dataclasses import replace

    from ..campaigns.trends import DURATION_RANGES
    rules = rules or {}
    tpl = get_template(rules.get("template") or template_id)
    g = genes or {}
    changes: dict[str, Any] = {}
    if "subtitulos_mayusculas" in g:
        changes["uppercase"] = g["subtitulos_mayusculas"] == "si"
    if "palabras_por_bloque" in g:
        changes["words_per_chunk"] = int(g["palabras_por_bloque"])
    if "emojis" in g:
        changes["allow_emojis"] = g["emojis"] == "si"
    if "gancho_adelantado" in g:
        changes["hook_first"] = g["gancho_adelantado"] == "si"
    if g.get("duracion") in DURATION_RANGES:
        changes["min_len"], changes["max_len"] = DURATION_RANGES[g["duracion"]]
    if rules.get("min_duration"):
        changes["min_len"] = max(float(rules["min_duration"]), changes.get("min_len", tpl.min_len))
    if rules.get("max_duration"):
        changes["max_len"] = min(float(rules["max_duration"]), changes.get("max_len", tpl.max_len))
    if changes.get("min_len", tpl.min_len) > changes.get("max_len", tpl.max_len):
        changes["max_len"] = changes.get("min_len", tpl.min_len) + 15
    return replace(tpl, **changes)
RENDER_TOP = 5        # clips que se renderizan por video (el resto queda como candidato)
MAX_FIXES = 2


def _is_zip(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(4) == b"PK\x03\x04"
    except OSError:
        return False


def _is_document(path: Path) -> bool:
    """PDF, HTML, Office/zip o texto: no es un video aunque se haya guardado como .mp4."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(512).lstrip()
    except OSError:
        return False
    return head.startswith((b"%PDF", b"<!DOCTYPE", b"<!doctype", b"<html", b"<HTML", b"PK\x03\x04", b"{\\rtf"))


def _update_source(state: AppState, sid: int, **fields: Any) -> None:
    with state.sessions.begin() as db:
        src = db.get(SourceVideo, sid)
        for k, v in fields.items():
            setattr(src, k, v)


def _update_clip(state: AppState, cid: int, **fields: Any) -> None:
    with state.sessions.begin() as db:
        clip = db.get(Clip, cid)
        for k, v in fields.items():
            setattr(clip, k, v)


def make_clip_handlers(state: AppState, notify=None, *, transcriber: Transcriber | None = None,
                       ai: LocalAI | None = None, http=None) -> dict[str, Any]:
    s = state.settings
    transcriber = transcriber or WhisperTranscriber(s.whisper_model, s.models_dir)
    ai = ai if ai is not None else LocalAI(s.ollama_url, s.llm_model, s.vision_model)

    async def _notify(text: str) -> None:
        if notify is not None:
            try:
                await notify(text)
            except Exception:  # noqa: BLE001 - un aviso fallido no rompe la cadena
                log.warning("No se pudo enviar el aviso")

    def _fail_source(sid: int, msg: str) -> None:
        with state.sessions.begin() as db:
            src = db.get(SourceVideo, sid)
            src.status, src.error = "failed", msg[:500]
            record(db, "worker", "source.failed", source_id=sid, error=msg[:200])

    async def source_import(p: dict) -> dict:
        sid = p["source_id"]
        with state.sessions() as db:
            src = db.get(SourceVideo, sid)
        if src is None:
            raise PermanentError("Fuente inexistente")
        dest_dir = s.media_dir / "sources"
        try:
            if src.kind == "file":
                path = await asyncio.to_thread(sources.import_from_inbox, s.inbox_dir, src.origin, dest_dir)
            elif src.kind == "platform":
                # Solo con permiso del brief: se vuelven a comprobar canal y fechas con los datos reales.
                with state.sessions() as db:
                    camp = db.get(Campaign, src.campaign_id) if src.campaign_id else None
                    rules = dict(camp.rules or {}) if camp else {}
                    usable = camp is not None and camp.status == "active"
                if not usable:
                    raise sources.SourceError("La campaña de este video ya no está activa")
                try:
                    path, info = await asyncio.to_thread(platform.download, src.origin, rules, dest_dir,
                                                         int(s.max_source_gb * 1024**3))
                except platform.LiveNotFinished:
                    _update_source(state, sid, status="waiting_live")
                    state.queue.enqueue("source_import", {"source_id": sid}, resource="net", max_attempts=3,
                                        delay=timedelta(minutes=30))
                    return {"waiting": "directo en curso"}
                if info.get("title") and not src.title:
                    _update_source(state, sid, title=str(info["title"])[:200])
            else:
                path = await sources.download(src.origin, dest_dir, int(s.max_source_gb * 1024**3), http=http)
            if src.kind == "url" and _is_zip(path):
                # Carpeta compartida (Dropbox la baja como .zip): el primer video es esta fuente,
                # el resto entra como fuentes nuevas de la misma campaña.
                vids = await asyncio.to_thread(sources.extract_zip_videos, path, dest_dir,
                                               int(s.max_source_gb * 1024**3))
                path.unlink(missing_ok=True)
                if not vids:
                    _update_source(state, sid, status="document", error="La carpeta no tiene videos")
                    return {"document": True}
                path = vids[0]
                for extra in vids[1:]:
                    rel = f"campaign-{src.campaign_id or 0}-{extra.name}"
                    s.inbox_dir.mkdir(parents=True, exist_ok=True)
                    extra.replace(s.inbox_dir / rel)
                    with state.sessions.begin() as db:
                        new = SourceVideo(kind="file", origin=rel, campaign_id=src.campaign_id, title=extra.stem[:200])
                        db.add(new)
                        db.flush()
                        new_id = new.id
                    state.queue.enqueue("source_import", {"source_id": new_id}, resource="net", max_attempts=3)
            if src.kind == "url" and _is_document(path):
                # Material de campaña que es un documento (p. ej. las "guidelines" en PDF), no un video.
                path.unlink(missing_ok=True)
                _update_source(state, sid, status="document", error="Es un documento, no un video: se ignora")
                return {"document": True}
            dur = await asyncio.to_thread(ff.duration, path)
        except (sources.SourceError, ff.FFError) as exc:
            _fail_source(sid, str(exc))
            raise PermanentError(str(exc)) from exc
        if dur < 10:
            _fail_source(sid, "El video dura menos de 10 s")
            raise PermanentError("Video demasiado corto")
        _update_source(state, sid, path=str(path), duration=round(dur, 2), status="imported")
        state.queue.enqueue("transcribe", {"source_id": sid}, resource="gpu", max_attempts=3)
        return {"path": path.name, "duration": dur}

    async def transcribe(p: dict) -> dict:
        sid = p["source_id"]
        with state.sessions() as db:
            src = db.get(SourceVideo, sid)
        tr = await asyncio.to_thread(cached_transcribe, transcriber, Path(src.path), src.language)
        if not tr.segments:
            # Sin voz: puede ser música o una actuación en vivo. Solo se sigue si la campaña lo admite
            # (material de campaña); un video propio sin voz no tiene de dónde sacar un buen clip.
            if not src.campaign_id:
                _fail_source(sid, "No se detectó voz en el video")
                raise PermanentError("Sin voz")
        _update_source(state, sid, status="transcribed", language=src.language or tr.language)
        state.queue.enqueue("analyze", {"source_id": sid}, resource="cpu", max_attempts=3)
        return {"segments": len(tr.segments), "language": tr.language}

    async def retranscribe(p: dict) -> dict:
        with state.sessions() as db:
            src = db.get(SourceVideo, p["source_id"])
        if src is None or not src.path or not Path(src.path).exists():
            _update_clip(state, p["clip_id"], status="expired")
            return {"skipped": "el video original ya no está en el disco"}
        await asyncio.to_thread(cached_transcribe, transcriber, Path(src.path), src.language)
        state.queue.enqueue("render", {"clip_id": p["clip_id"]}, resource="cpu", priority=20, max_attempts=3)
        return {"ok": True}

    async def analyze(p: dict) -> dict:
        sid = p["source_id"]
        with state.sessions() as db:
            src = db.get(SourceVideo, sid)
        video = Path(src.path)
        tr = Transcript.from_json(video.with_suffix(".transcript.json").read_text(encoding="utf-8"))
        rules = None
        with state.sessions() as db:
            if src.campaign_id:
                camp = db.get(Campaign, src.campaign_id)
                rules = camp.rules if camp else None
            from ..campaigns.trends import choose_style
            scopes = sorted(set(db.scalars(select(StyleGene.scope))) | {"global"})
            style = choose_style(db, scopes)
        tpl = styled_template(src.template, style["genes"], rules)
        sig = await asyncio.to_thread(signals.compute, video, tr)
        max_clips = max(3, min(12, int(tr.duration // 180) + 3))
        from ..learning import learned_weights
        cands = scoring.find_candidates(sig, tr, min_len=tpl.min_len, max_len=tpl.max_len, max_clips=max_clips,
                                        learned=learned_weights(state))
        brief_now = ""
        if src.campaign_id:
            with state.sessions() as db:
                camp0 = db.get(Campaign, src.campaign_id)
                brief_now = (camp0.brief_text or "") if camp0 else ""
        music = bool(src.campaign_id) and bool(re.search(
            r"live performance|concert|keep the (?:original )?live audio|music video|actuaci[oó]n en vivo", brief_now, re.I))
        if src.campaign_id and (music or not cands):
            # Música / actuación en vivo o videos cortos de la campaña: modo música.
            min_len = float((rules or {}).get("min_duration") or 8)
            cands = scoring.music_candidates(sig, tr.duration or float(src.duration or 0), min_len=max(min_len, 8),
                                             max_len=min(tpl.max_len, 45.0), max_clips=3)
            tpl_tighten_off = True
            with state.sessions() as db:
                camp = db.get(Campaign, src.campaign_id)
                lines = scoring.screen_text_lines(camp.brief_text if camp else "")
                camp_name = camp.name if camp else ""
                # Rotación por campaña (no por video), para no repetir la misma frase en todos los clips.
                used = db.scalar(select(func.count(Clip.id)).join(SourceVideo, SourceVideo.id == Clip.source_id)
                                 .where(SourceVideo.campaign_id == src.campaign_id)) or 0
            for n, c in enumerate(cands):
                line = lines[(used + n) % len(lines)] if lines else ""
                c.detail = {**c.detail, "screen_text": line}
                c.text = line
                c.title_override = (f"{line} | {camp_name}" if line else camp_name)[:100]
        else:
            tpl_tighten_off = False
        if not cands:
            _fail_source(sid, "No hay tramos con la duración de la plantilla")
            raise PermanentError("Sin candidatos")
        ids = []
        with state.sessions.begin() as db:
            for c in cands:
                keep = c.keep if (tpl.tighten and not tpl_tighten_off) else [(c.start, c.end)]
                clip = Clip(source_id=sid, start=c.start, end=c.end, score=c.score,
                            score_detail={**c.detail, "keep": [list(k) for k in keep],
                                          "genes": style["genes"], "explored": style["explored"]},
                            title=getattr(c, "title_override", None) or scoring.heuristic_title(c.text),
                            text=c.text[:4000], template=tpl.id,
                            hook=(c.hook if tpl.hook_first else None))
                db.add(clip)
                db.flush()
                ids.append(clip.id)
            db.get(SourceVideo, sid).status = "analyzed"
            record(db, "worker", "source.analyzed", source_id=sid, candidates=len(ids))
        state.queue.enqueue("rank", {"source_id": sid}, resource="gpu", max_attempts=2)
        return {"candidates": len(ids)}

    async def rank(p: dict) -> dict:
        sid = p["source_id"]
        with state.sessions() as db:
            src = db.get(SourceVideo, sid)
            clips = list(db.scalars(select(Clip).where(Clip.source_id == sid, Clip.status == "candidate")))
        ai_used = False
        if await ai.available(ai.text_model):
            # Modo música: el título sale del texto en pantalla y la campaña; la IA no lo reescribe.
            items = [{"id": c.id, "text": c.text, "score": c.score} for c in clips
                     if not (c.score_detail or {}).get("modo")]
            got = await ai.titles_and_rerank(items, src.language or "es") if items else {}
            ai_used = bool(got)
            with state.sessions.begin() as db:
                for c in clips:
                    if c.id in got:
                        clip = db.get(Clip, c.id)
                        clip.title = got[c.id]["title"]
                        interest = got[c.id]["interest"]
                        clip.score_detail = {**clip.score_detail, "ia": interest}
                        clip.score = round(0.75 * clip.score + 2.5 * interest, 2)
                        c.score = clip.score
        clips.sort(key=lambda c: c.score, reverse=True)
        for c in clips[:RENDER_TOP]:
            _update_clip(state, c.id, status="rendering")
            state.queue.enqueue("render", {"clip_id": c.id}, resource="cpu", max_attempts=3)
        return {"rendered": min(len(clips), RENDER_TOP), "ai": ai_used}

    def _transcript_for(clip: Clip, video: Path) -> Transcript:
        alt = (clip.score_detail or {}).get("transcript")
        if alt:
            path = Path(alt).resolve()
            if not path.is_relative_to(s.media_dir.resolve()):
                raise PermanentError("Transcripción fuera de la carpeta media")
            return Transcript.from_json(path.read_text(encoding="utf-8"))
        return Transcript.from_json(video.with_suffix(".transcript.json").read_text(encoding="utf-8"))

    def _render_sync(clip: Clip, src: SourceVideo, allow_emojis: bool | None = None) -> tuple[Path, Path, float]:
        video = Path(src.path)
        tr = _transcript_for(clip, video)
        rules = None
        if src.campaign_id:
            with state.sessions() as db:
                camp = db.get(Campaign, src.campaign_id)
                rules = camp.rules if camp else None
        tpl = styled_template(clip.template, (clip.score_detail or {}).get("genes"), rules)
        if allow_emojis is not None:
            from dataclasses import replace
            tpl = replace(tpl, allow_emojis=allow_emojis)
        keep = [tuple(k) for k in clip.score_detail.get("keep", [[clip.start, clip.end]])]
        plan = render.build_plan(tr, clip.start, clip.end, keep, clip.hook)
        out = s.media_dir / "clips" / f"clip-{clip.id}.mp4"
        render.render_clip(video, plan, tpl, out, screen_text=(clip.score_detail or {}).get("screen_text"))
        cover_at = 0.5 if clip.hook else min(plan.duration / 3, 3.0)
        cover = render.render_cover(out, cover_at, clip.title, tpl, out.with_suffix(".jpg"))
        return out, cover, plan.duration

    async def render_job(p: dict) -> dict:
        cid = p["clip_id"]
        with state.sessions() as db:
            clip = db.get(Clip, cid)
            src = db.get(SourceVideo, clip.source_id) if clip else None
        if clip is None or src is None:
            raise PermanentError("Clip inexistente")
        if not src.path or not Path(src.path).exists():
            # El video original ya se limpió del disco: el clip caduca, no es un fallo.
            _update_clip(state, cid, status="expired")
            return {"skipped": "el video original ya no está en el disco"}
        if not (clip.score_detail or {}).get("transcript") \
                and not Path(src.path).with_suffix(".transcript.json").exists():
            # La transcripción se perdió (limpieza): se rehace en la GPU y luego se vuelve a editar.
            state.queue.enqueue("retranscribe", {"source_id": src.id, "clip_id": cid}, resource="gpu",
                                priority=p.get("priority", 50), max_attempts=2)
            return {"waiting": "rehaciendo la transcripción"}
        try:
            out, cover, dur = await asyncio.to_thread(_render_sync, clip, src, p.get("allow_emojis"))
        except ff.FFError as exc:
            _update_clip(state, cid, status="discarded", inspection={"ok": False, "error": str(exc)[:500]})
            raise PermanentError(str(exc)) from exc
        _update_clip(state, cid, status="inspecting", video_path=str(out), cover_path=str(cover),
                     score_detail={**clip.score_detail, "duration": round(dur, 2)})
        state.queue.enqueue("inspect", {"clip_id": cid}, resource="cpu", max_attempts=2)
        return {"file": out.name, "duration": round(dur, 2)}

    async def inspect_job(p: dict) -> dict:
        cid = p["clip_id"]
        with state.sessions() as db:
            clip = db.get(Clip, cid)
        if clip is None or not clip.video_path:
            raise PermanentError("Clip sin video")
        tpl = styled_template(clip.template, (clip.score_detail or {}).get("genes"), None)
        path = Path(clip.video_path)
        expected = clip.score_detail.get("duration")
        subtitle_text = " ".join(filter(None, [clip.hook["text"] if clip.hook else "", clip.text]))
        tpl_genes = (clip.score_detail or {}).get("genes")
        tpl = styled_template(clip.template, tpl_genes, None)
        rep = await inspector.inspect(path, tpl, subtitle_text=subtitle_text, expected=expected, ai=ai,
                                      context=f"clip titulado '{clip.title[:80]}'")
        if rep.ok:
            _update_clip(state, cid, status="ready", inspection=rep.to_dict())
            with state.sessions.begin() as db:
                record(db, "worker", "clip.ready", clip_id=cid, score=clip.score)
            return {"ok": True}
        if rep.fixable and clip.fix_attempts < MAX_FIXES:
            codes = {i.code for i in rep.issues}
            _update_clip(state, cid, fix_attempts=clip.fix_attempts + 1, inspection=rep.to_dict())
            if "glyphs" in codes:
                _update_clip(state, cid, status="rendering")
                state.queue.enqueue("render", {"clip_id": cid, "allow_emojis": False}, resource="cpu")
                return {"fix": "rerender_sin_emojis"}
            await asyncio.to_thread(inspector.fix_file, path, rep, path, False)
            _update_clip(state, cid, score_detail={**clip.score_detail, "duration": None})
            state.queue.enqueue("inspect", {"clip_id": cid}, resource="cpu", max_attempts=2)
            return {"fix": "reencode", "issues": sorted(codes)}
        _update_clip(state, cid, status="discarded", inspection=rep.to_dict())
        with state.sessions.begin() as db:
            record(db, "worker", "clip.discarded", clip_id=cid, issues=[i.code for i in rep.issues])
        await _notify(f"ClipForge descartó el clip #{cid}: " + "; ".join(i.message for i in rep.issues)[:600])
        return {"ok": False, "discarded": True}

    async def translate_clip(p: dict) -> dict:
        """Crea la versión en inglés de un clip listo (subtítulos y título traducidos)."""
        from .translate import build_translated, segments_in
        cid, target = p["clip_id"], p.get("target", "en")
        with state.sessions() as db:
            clip = db.get(Clip, cid)
            src = db.get(SourceVideo, clip.source_id) if clip else None
        if clip is None or src is None:
            raise PermanentError("Clip inexistente")
        source_lang = (clip.score_detail or {}).get("lang") or src.language or "es"
        if source_lang == target:
            raise PermanentError("El clip ya está en ese idioma")
        if not await ai.available(ai.text_model):
            raise PermanentError("La traducción necesita Qwen3 en Ollama")
        video = Path(src.path)
        tr = Transcript.from_json(video.with_suffix(".transcript.json").read_text(encoding="utf-8"))
        segs = segments_in(tr, clip.start, clip.end, clip.hook)
        texts = await ai.translate([sg.text for sg in segs] + [clip.title], source_lang, target)
        if not texts:
            raise RuntimeError("Traducción incompleta")  # se reintenta
        title = texts.pop()[:100]
        new_tr = build_translated(tr, segs, texts, target)
        out = s.media_dir / "clips" / f"clip-{cid}.{target}.transcript.json"
        out.write_text(new_tr.to_json(), encoding="utf-8")
        hook = None
        if clip.hook:
            hseg = next((x for x in new_tr.segments if abs(x.start - clip.hook["start"]) < 0.01), None)
            hook = {**clip.hook, "text": hseg.text if hseg else clip.hook["text"]}
        with state.sessions.begin() as db:
            twin = Clip(source_id=clip.source_id, start=clip.start, end=clip.end, score=clip.score,
                        score_detail={**(clip.score_detail or {}), "lang": target, "transcript": str(out),
                                      "translated_from": cid, "duration": None},
                        title=title, text=" ".join(texts)[:4000], template=clip.template, hook=hook,
                        status="rendering")
            db.add(twin)
            db.flush()
            twin_id = twin.id
            record(db, "worker", "clip.translated", clip_id=cid, twin_id=twin_id, target=target)
        state.queue.enqueue("render", {"clip_id": twin_id}, resource="cpu", max_attempts=3)
        return {"clip_id": twin_id}

    return {"translate_clip": translate_clip, "source_import": source_import, "transcribe": transcribe, "retranscribe": retranscribe, "analyze": analyze, "rank": rank,
            "render": render_job, "inspect": inspect_job}
