from __future__ import annotations

import asyncio
import shutil
from pathlib import Path

import httpx
import numpy as np
import pytest

from clipforge.clips import ff, inspector, render, scoring, sources
from clipforge.clips.signals import Signals
from clipforge.clips.templates import get_template
from clipforge.clips.transcribe import Segment, Transcript, Word

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="sin FFmpeg")

PHRASES = [
    "Hoy os cuento algo que nadie sabe.", "Empecé a programar con doce años.", "Y no tenía ordenador propio.",
    "Iba a la biblioteca cada tarde.", "Un día pasó algo increíble!", "No puede ser, me dije.",
    "El bibliotecario era programador.", "Me enseñó todo lo que sé.", "Por qué nadie habla de esto?",
    "La verdad es que cambió mi vida.", "Después monté mi primera empresa.", "Fracasó en seis meses.",
    "Pero aprendí muchísimo.", "Ahora os explico el secreto.", "Es más simple de lo que pensáis.",
    "Constancia y curiosidad.", "Nada más.", "Gracias por ver el video.",
]


def fake_transcript(duration: float) -> Transcript:
    segs, t = [], 1.0
    i = 0
    while t + 3 < duration:
        text = PHRASES[i % len(PHRASES)]
        words, wt = [], t
        for w in text.split():
            words.append(Word(round(wt, 2), round(wt + 0.32, 2), w))
            wt += 0.38
        segs.append(Segment(t, round(wt, 2), text, words))
        t = wt + 0.9
        i += 1
    return Transcript("es", duration, segs)


class FakeTranscriber:
    def transcribe(self, audio_path: Path, language: str | None = None) -> Transcript:
        return fake_transcript(ff.duration(audio_path))


class NoAI:
    vision_model = text_model = "none"

    async def available(self, model: str) -> bool:
        return False


def make_video(path: Path, seconds: int = 75) -> Path:
    # Horizontal 1280x720 con tono que sube de volumen en el medio (un "momento").
    ff.ffmpeg("-f", "lavfi", "-i", f"testsrc2=s=1280x720:r=25:d={seconds}",
              "-f", "lavfi", "-i", f"sine=f=330:d={seconds}",
              "-filter_complex", "[1:a]volume='if(between(t,30,40),1.0,0.15)':eval=frame[a]",
              "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
              "-shortest", "-y", str(path))
    return path


# ---------- Fuentes ----------

def test_platform_links_are_refused():
    for url in ["https://www.youtube.com/watch?v=x", "https://kick.com/a", "https://www.twitch.tv/v/1"]:
        with pytest.raises(sources.SourceError):
            sources.normalize_url(url)
    with pytest.raises(sources.SourceError):
        sources.normalize_url("http://example.com/a.mp4")
    with pytest.raises(sources.SourceError):
        sources.normalize_url("https://user:pw@example.com/a.mp4")


def test_drive_and_dropbox_become_direct():
    assert "drive.usercontent.google.com" in sources.normalize_url("https://drive.google.com/file/d/AbC_1/view")
    assert "dl=1" in sources.normalize_url("https://www.dropbox.com/s/x/v.mp4?dl=0")


def test_private_ips_blocked():
    with pytest.raises(sources.SourceError):
        sources.check_public_host("127.0.0.1")
    with pytest.raises(sources.SourceError):
        sources.check_public_host("10.0.0.5")


def test_inbox_cannot_escape(tmp_path):
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    (tmp_path / "secret.mp4").write_bytes(b"x")
    with pytest.raises(sources.SourceError):
        sources.import_from_inbox(inbox, "../secret.mp4", tmp_path / "out")


def test_download_size_limit_and_redirect_revalidated(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/r":
            return httpx.Response(302, headers={"location": "https://evil.local/x.mp4"})
        return httpx.Response(200, content=b"0" * 5000, headers={"content-type": "video/mp4"})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    checked = []

    def resolve(host):
        checked.append(host)
        if host.endswith(".local"):
            raise sources.SourceError("privada")

    with pytest.raises(sources.SourceError):
        asyncio.run(sources.download("https://cdn.example.com/v.mp4", tmp_path, 1000, client, resolve))
    with pytest.raises(sources.SourceError):
        asyncio.run(sources.download("https://cdn.example.com/r", tmp_path, 10**6, client, resolve))
    assert "evil.local" in checked
    ok = asyncio.run(sources.download("https://cdn.example.com/v.mp4", tmp_path, 10**6, client, resolve))
    assert ok.stat().st_size == 5000 and not list(tmp_path.glob("*.part"))


# ---------- Fórmula ----------

def test_scoring_prefers_hook_and_loud_moment():
    tr = fake_transcript(120)
    n = 120
    audio = np.zeros(n)
    audio[60:75] = 3.0
    text = np.zeros(n)
    text[60:64] = 1.0
    sig = Signals(n, audio, np.zeros(n), np.zeros(n), np.zeros(n), text, np.zeros(n))
    cands = scoring.find_candidates(sig, tr, min_len=15, max_len=40, max_clips=3)
    assert cands and cands[0].start <= 64 and cands[0].end >= 60
    assert all(0 <= c.score <= 100 for c in cands)
    # sin solapes
    spans = sorted((c.start, c.end) for c in cands)
    assert all(a[1] <= b[0] for a, b in zip(spans, spans[1:]))


def test_tighten_removes_long_silences():
    tr = Transcript("es", 20, [Segment(0, 2, "hola que tal", [Word(0, .5, "hola"), Word(.6, 1, "que"),
                                                              Word(4, 4.5, "tal")])])
    keep = scoring.tighten(tr, 0, 5)
    assert len(keep) == 2


def test_ass_escapes_and_highlights():
    tpl = get_template("blur")
    ass = render.build_ass([Word(0, .4, "hola{\\pos(0,0)}"), Word(.5, .9, "mundo")], tpl)
    assert "{\\pos(0,0)}" not in ass and "HOLA(/POS(0,0))" in ass
    assert ass.count("Dialogue:") == 2


def test_missing_glyphs_detected():
    assert inspector.missing_glyphs("HOLA 😂") == []
    assert inspector.missing_glyphs("こんにちは")  # japonés no está en la fuente


# ---------- Render + inspector de punta a punta ----------

@needs_ffmpeg
def test_render_and_inspect_end_to_end(tmp_path):
    src = make_video(tmp_path / "src.mp4", 40)
    tr = fake_transcript(40)
    tpl = get_template("blur")
    keep = scoring.tighten(tr, 5, 30)
    hook = {"start": tr.segments[5].start, "end": tr.segments[5].end, "text": tr.segments[5].text}
    plan = render.build_plan(tr, 5, 30, keep, hook)
    out = render.render_clip(src, plan, tpl, tmp_path / "clips" / "c.mp4", use_nvenc=False)
    rep = asyncio.run(inspector.inspect(out, tpl, subtitle_text=" ".join(s.text for s in tr.segments),
                                        expected=plan.duration))
    assert rep.ok, rep.to_dict()
    assert rep.facts["resolution"] == "1080x1920"
    assert abs(rep.facts["lufs"] + 14) <= 1.5
    assert inspector.moov_before_mdat(out)
    cover = render.render_cover(out, 1.0, "Título de prueba", tpl, tmp_path / "clips" / "c.jpg")
    assert cover.stat().st_size > 10_000


@needs_ffmpeg
def test_inspector_flags_and_fixes_bad_file(tmp_path):
    bad = tmp_path / "bad.mp4"
    ff.ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=25:d=8", "-f", "lavfi", "-i", "sine=f=440:d=8",
              "-af", "volume=0.05", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
              "-y", str(bad))
    tpl = get_template("blur")
    rep = asyncio.run(inspector.inspect(bad, tpl))
    codes = {i.code for i in rep.issues}
    assert {"resolution", "faststart", "loudness"} <= codes
    assert rep.fixable
    inspector.fix_file(bad, rep, bad)
    rep2 = asyncio.run(inspector.inspect(bad, tpl))
    assert rep2.ok, rep2.to_dict()


@needs_ffmpeg
def test_pipeline_through_api(tmp_path, settings):
    from fastapi.testclient import TestClient

    from clipforge.api.app import create_app

    app = create_app(settings, start_worker=False, clip_deps={"transcriber": FakeTranscriber(), "ai": NoAI()})
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers["Authorization"] = f"Bearer {settings.session_file.read_text()}"
        make_video(settings.inbox_dir / "mi video.mp4", 75)
        assert c.get("/api/inbox").json()[0]["file"] == "mi video.mp4"
        r = c.post("/api/sources", json={"file": "mi video.mp4", "template": "blur"})
        assert r.status_code == 201
        assert c.post("/api/sources", json={"url": "https://youtu.be/x"}).status_code == 422
        worker = app.state.cf.worker
        for _ in range(40):
            if not asyncio.run(worker.run_once()):
                break
        srcs = c.get("/api/sources").json()
        assert srcs[0]["status"] == "analyzed", srcs
        clips = c.get("/api/clips").json()
        ready = [x for x in clips if x["status"] == "ready"]
        assert ready, clips
        detail = c.get(f"/api/clips/{ready[0]['id']}").json()
        assert detail["inspection"]["ok"] and detail["video_url"].startswith("/media/clip/")
        # Enlace firmado: funciona sin token y caduca si se altera.
        anon = TestClient(app, base_url="http://127.0.0.1")
        assert anon.get(detail["video_url"]).status_code == 200
        assert anon.get(detail["video_url"].replace("sig=", "sig=0")).status_code == 403
        assert c.get("/api/overview").json()["clips"].get("ready")


def test_strip_think_removes_hidden_reasoning():
    from clipforge.clips.llm import _strip_think
    assert _strip_think('<think>hmm</think>\n{"a": 1}') == '{"a": 1}'
    assert _strip_think(' {"a": 1} ') == '{"a": 1}'


def test_document_detected_as_not_video(tmp_path):
    from clipforge.clips.pipeline import _is_document
    pdf = tmp_path / "guidelines.mp4"
    pdf.write_bytes(b"%PDF-1.7\n...")
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    assert _is_document(pdf) and not _is_document(vid)


def test_zip_folder_extracts_only_videos(tmp_path):
    import zipfile

    from clipforge.clips.sources import extract_zip_videos
    z = tmp_path / "f.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("Live/../../evil.mp4", b"v1")
        zf.writestr("Live/perf.MOV", b"v2")
        zf.writestr("notes.pdf", b"%PDF")
    out = extract_zip_videos(z, tmp_path / "out", 10_000)
    assert len(out) == 2 and all(p.parent == tmp_path / "out" for p in out)
    assert sorted(p.suffix for p in out) == [".mov", ".mp4"]


def test_music_mode_candidates_and_screen_text():
    import numpy as np

    from clipforge.clips.scoring import music_candidates, screen_text_lines
    from clipforge.clips.signals import Signals
    n = 190
    z = np.zeros(n)
    audio = z.copy(); audio[100:130] = 3.0
    sig = Signals(n, audio, z, z, z, z, z)
    short = music_candidates(sig, 25.0)
    assert len(short) == 1 and short[0].end == 25.0
    long = music_candidates(sig, 190.0, max_clips=2)
    assert long and 95 <= long[0].start <= 102
    brief = ("ON SCREEN TEXT   REQUIRED\nEvery clip needs text.\nANGLE\nEXAMPLE LINES\nBritish invasion of Nashville\n"
             "The british invasion of nashville was not on my 2026 bingo card 😭\n"
             "This collab sounds even better live\nCAPTIONS & TAGGING\nUse #cmas on every post.")
    lines = screen_text_lines(brief)
    assert "this collab sounds even better live" in lines and not any("#" in l for l in lines)


def test_screen_text_in_subtitles():
    from clipforge.clips.render import build_ass
    from clipforge.clips.templates import get_template
    ass = build_ass([], get_template("blur"), "this collab sounds even better live", 12.0)
    assert "Top" in ass and "THIS COLLAB" not in ass and "this collab sounds even better live" in ass


def test_screen_text_skips_instructions_from_real_doc():
    from clipforge.clips.scoring import screen_text_lines
    brief = ("WHAT TO DO\n1. Download the performance from the approved folder.\n"
             "3. Add on screen text from the bank below, or write your own in the same voice.\n"
             "4. Keep the live audio. No added music.\n"
             "ON SCREEN TEXT REQUIRED\nEvery clip needs text. Lowercase, short, one idea per line.\n"
             "ANGLE\nEXAMPLE LINES\nBritish invasion of Nashville\n"
             "The british invasion of nashville was not on my 2026 bingo card 😭\n"
             "The way their voices blend live 😭\nCAPTIONS & TAGGING\n")
    lines = screen_text_lines(brief)
    assert lines[:2] == ["the british invasion of nashville was not on my 2026 bingo card 😭",
                         "the way their voices blend live 😭"]
    assert not any("bank" in l or "audio" in l for l in lines)
