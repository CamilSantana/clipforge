"""Qué está haciendo ClipForge ahora, dicho con palabras (para el estado "Trabajando" del dashboard)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select

from .storage.models import Account, Campaign, Clip, Job, Publication, SourceVideo

RESOURCE_NAMES = {"gpu": "Tarjeta gráfica", "cpu": "Procesador", "net": "Internet"}

# Texto base por tipo de trabajo; {clip}, {source}, {account}, {campaign} se rellenan si se conocen.
VERBS = {
    "source_import": "Bajando el video {source}",
    "transcribe": "Escuchando y transcribiendo {source}",
    "retranscribe": "Rehaciendo la transcripción de {source} para editar el clip {clip}",
    "analyze": "Buscando los mejores momentos de {source}",
    "rank": "Eligiendo los mejores clips de {source}",
    "render": "Editando el clip {clip}",
    "inspect": "Revisando la calidad del clip {clip}",
    "translate_clip": "Traduciendo al inglés el clip {clip}",
    "publish": "Subiendo el clip {clip} a {account}",
    "cr_submit": "Enviando a Content Rewards el clip de {account} ({campaign})",
    "verify_upload": "Comprobando que el clip de {account} quedó bien publicado",
    "metrics": "Leyendo las vistas del clip de {account}",
    "autopilot": "Planificando las próximas subidas",
    "campaigns_sync": "Actualizando la lista de campañas",
    "cr_briefs": "Leyendo las reglas de las campañas unidas",
    "cr_autojoin": "Buscando campañas nuevas que encajen con tus canales para unirse",
    "sources_scan": "Buscando videos nuevos para las campañas",
    "trends_scan": "Mirando tendencias",
    "cleanup": "Limpiando el disco",
    "backup": "Haciendo copia de seguridad",
    "report": "Preparando el informe semanal",
}


# Cómo se nombra lo que espera en cola ("En cola: 3 clips por editar · 2 subidas programadas").
QUEUE_NAMES = {
    "source_import": "videos por bajar", "transcribe": "videos por transcribir",
    "retranscribe": "transcripciones por rehacer", "analyze": "videos por analizar",
    "rank": "videos por puntuar", "render": "clips por editar", "inspect": "clips por revisar",
    "translate_clip": "clips por traducir", "publish": "subidas programadas", "cr_submit": "envíos a Content Rewards",
    "verify_upload": "subidas por comprobar", "metrics": "lecturas de vistas", "autopilot": "planificaciones",
    "campaigns_sync": "actualizaciones de campañas", "cr_briefs": "reglas por leer", "cr_autojoin": "búsquedas de campañas", "sources_scan": "búsquedas de videos",
    "trends_scan": "lecturas de tendencias", "cleanup": "limpiezas", "backup": "copias", "report": "informes",
}


def _short(text: str | None, n: int = 48) -> str:
    t = (text or "").strip()
    return t if len(t) <= n else t[: n - 1] + "…"


def describe(db, kind: str, payload: dict[str, Any]) -> str:
    ctx = {"clip": "", "source": "", "account": "una cuenta", "campaign": "su campaña"}
    pub = db.get(Publication, payload["publication_id"]) if payload.get("publication_id") else None
    clip_id = payload.get("clip_id") or (pub.clip_id if pub else None)
    clip = db.get(Clip, clip_id) if clip_id else None
    src_id = payload.get("source_id") or (clip.source_id if clip else None)
    src = db.get(SourceVideo, src_id) if src_id else None
    if clip:
        ctx["clip"] = f"“{_short(clip.title)}”" if clip.title else f"#{clip.id}"
    if src:
        ctx["source"] = f"“{_short(src.title or src.origin)}”"
    if pub:
        acc = db.get(Account, pub.account_id)
        if acc:
            ctx["account"] = acc.handle
        if pub.campaign_id:
            camp = db.get(Campaign, pub.campaign_id)
            if camp:
                ctx["campaign"] = _short(camp.name, 40)
        if not clip and pub.title:
            ctx["clip"] = f"“{_short(pub.title)}”"
    text = VERBS.get(kind, kind.replace("_", " ").capitalize()).format(**ctx)
    return " ".join(text.split())


def now_doing(state) -> dict[str, Any]:
    """Trabajos en curso con su descripción + lo que espera en cola, agrupado."""
    running = []
    with state.sessions() as db:
        for res, cur in sorted(state.worker.current.items()):
            res = cur.get("resource", res)
            running.append({"resource": res, "resource_name": RESOURCE_NAMES.get(res, res), "kind": cur["kind"],
                            "text": describe(db, cur["kind"], cur["payload"]), "since": cur["since"]})
        queued = dict(db.execute(select(Job.kind, func.count()).where(Job.status == "queued")
                                 .group_by(Job.kind)).all())
        from datetime import UTC, datetime
        now = datetime.now(UTC)
        nxt = None
        for job in db.scalars(select(Job).where(Job.status == "queued").order_by(Job.priority, Job.id).limit(200)):
            ra = job.run_after
            if ra is None or (ra if ra.tzinfo else ra.replace(tzinfo=UTC)) <= now:
                nxt = job
                break
        next_text = describe(db, nxt.kind, nxt.payload or {}) if nxt else None
    waiting = [{"kind": k, "count": n, "text": QUEUE_NAMES.get(k, k.replace("_", " "))}
               for k, n in sorted(queued.items(), key=lambda kv: -kv[1])]
    return {"running": running, "queued": waiting, "next": next_text, "paused": state.worker.paused}
