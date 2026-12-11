"""Render del clip vertical: tramos → plantilla → subtítulos palabra a palabra → audio a -14 LUFS.

Salida estándar (la que comprueba el inspector): 1080x1920, 30 fps constantes, H.264
High yuv420p ~10 Mbps, AAC 48 kHz estéreo 192 kbps, moov al inicio (+faststart).
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import ff
from .templates import H, SAFE_LEFT, SAFE_RIGHT, W, Template
from .transcribe import Transcript, Word

FONTS_DIR = Path(__file__).parent / "fonts"
TARGET_LUFS, TARGET_TP, TARGET_LRA = -14.0, -1.0, 11.0
MAX_PIECES = 40


@dataclass
class RenderPlan:
    pieces: list[tuple[float, float]]  # tramos del video original, en orden de salida
    words: list[Word]                  # palabras ya en la línea de tiempo de salida

    @property
    def duration(self) -> float:
        return sum(b - a for a, b in self.pieces)


def merge_small_gaps(pieces: list[tuple[float, float]], limit: int = MAX_PIECES) -> list[tuple[float, float]]:
    pieces = sorted(pieces)
    while len(pieces) > limit:
        gaps = [(pieces[i + 1][0] - pieces[i][1], i) for i in range(len(pieces) - 1)]
        _, i = min(gaps)
        pieces[i:i + 2] = [(pieces[i][0], pieces[i + 1][1])]
    return pieces


def build_plan(tr: Transcript, start: float, end: float, keep: list[tuple[float, float]] | None,
               hook: dict | None) -> RenderPlan:
    body = merge_small_gaps(keep or [(start, end)])
    pieces: list[tuple[float, float]] = []
    if hook:
        pieces.append((hook["start"], hook["end"]))
    pieces.extend(body)
    words: list[Word] = []
    offset = 0.0
    for a, b in pieces:
        for w in tr.words:
            if w.start >= a - 0.01 and w.end <= b + 0.01:
                words.append(Word(round(offset + w.start - a, 3), round(offset + w.end - a, 3), w.text, w.prob))
        offset += b - a
    return RenderPlan(pieces, words)


# ---------- Subtítulos ASS ----------

def _ass_time(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_color(rgb: str) -> str:
    rgb = rgb.strip("#")
    return f"&H00{rgb[4:6]}{rgb[2:4]}{rgb[0:2]}".upper()


def clean_text(text: str, allow_emojis: bool) -> str:
    """Quita llaves/barras (sintaxis ASS) y, si la plantilla no admite emojis, los emojis."""
    text = text.replace("{", "(").replace("}", ")").replace("\\", "/")
    if not allow_emojis:
        text = "".join(ch for ch in text if unicodedata.category(ch) != "So")
    return text.strip()


def chunk_words(words: list[Word], size: int) -> list[list[Word]]:
    chunks: list[list[Word]] = []
    for w in words:
        if (not chunks or len(chunks[-1]) >= size or w.start - chunks[-1][-1].end > 0.7
                or chunks[-1][-1].text.endswith((".", "?", "!"))):
            chunks.append([w])
        else:
            chunks[-1].append(w)
    return chunks


def build_ass(words: list[Word], tpl: Template, screen_text: str | None = None, duration: float = 0) -> str:
    style = (f"Style: Main,{tpl.font},{tpl.font_size},{_ass_color(tpl.color)},{_ass_color(tpl.highlight)},"
             f"&H00000000,&H64000000,0,0,0,0,100,100,0,0,1,{tpl.outline},2,5,"
             f"{SAFE_LEFT},{SAFE_RIGHT},0,1")
    head = ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
            f"PlayResX: {W}\nPlayResY: {H}\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding\n" + style + "\n"
            f"Style: Top,{tpl.font},64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,"
            f"1,6,2,8,{SAFE_LEFT + 30},{SAFE_RIGHT + 30},0,1\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    lines = []
    if screen_text and duration > 0:  # texto en pantalla fijo (lo exigen algunas campañas), arriba en zona segura
        txt = clean_text(screen_text, tpl.allow_emojis).replace("\n", "\\N")
        lines.append(f"Dialogue: 1,{_ass_time(0)},{_ass_time(duration)},Top,,0,0,0,,{{\\an8\\pos({W // 2},300)}}{txt}")
    pos = f"\\an5\\pos({W // 2},{tpl.subtitle_y})"
    hl = _ass_color(tpl.highlight)
    chunks = chunk_words(words, tpl.words_per_chunk)
    for n, chunk in enumerate(chunks):
        limit = chunks[n + 1][0].start if n + 1 < len(chunks) else None
        texts = [clean_text(w.text, tpl.allow_emojis) for w in chunk]
        if tpl.uppercase:
            texts = [t.upper() for t in texts]
        for i, w in enumerate(chunk):
            start = w.start
            end = chunk[i + 1].start if i + 1 < len(chunk) else w.end + 0.15
            if limit is not None:
                end = min(end, limit)  # nunca dos frases a la vez en pantalla
            if end <= start:
                continue
            parts = [(f"{{\\c{hl}\\fscx108\\fscy108}}{t}{{\\r}}" if j == i else t) for j, t in enumerate(texts)]
            pop = "\\fad(40,0)" if i == 0 else ""
            lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Main,,0,0,0,,{{{pos}{pop}}}"
                         + " ".join(p for p in parts if p))
    return head + "\n".join(lines) + "\n"


def build_title_ass(title: str, tpl: Template) -> str:
    style = (f"Style: Title,{tpl.font},96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,0,0,0,0,100,100,0,0,"
             f"1,8,3,8,{SAFE_LEFT + 20},{SAFE_RIGHT + 20},0,1")
    text = clean_text(title, tpl.allow_emojis).upper()
    return ("[Script Info]\nScriptType: v4.00+\nWrapStyle: 0\nScaledBorderAndShadow: yes\n"
            f"PlayResX: {W}\nPlayResY: {H}\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
            "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
            "Alignment, MarginL, MarginR, MarginV, Encoding\n" + style + "\n\n[Events]\n"
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            f"Dialogue: 0,0:00:00.00,0:00:10.00,Title,,0,0,0,,{{\\an8\\pos({W // 2},330)}}{text}\n")


# ---------- Filtros ----------

def layout_filter(tpl: Template, src: str, out: str) -> str:
    if tpl.layout == "fill":
        return f"[{src}]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H}[{out}]"
    if tpl.layout == "split":
        cx, cy, cw, ch = tpl.cam_rect
        gx, gy, gw, gh = tpl.game_rect
        half = H // 2
        return (f"[{src}]split=2[lc][lg];"
                f"[lc]crop=iw*{cw}:ih*{ch}:iw*{cx}:ih*{cy},scale={W}:{half}:force_original_aspect_ratio=increase,"
                f"crop={W}:{half}[ltop];"
                f"[lg]crop=iw*{gw}:ih*{gh}:iw*{gx}:ih*{gy},scale={W}:{half}:force_original_aspect_ratio=increase,"
                f"crop={W}:{half}[lbot];[ltop][lbot]vstack=inputs=2[{out}]")
    # blur (por defecto)
    return (f"[{src}]split=2[lb][lf];"
            f"[lb]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=24:2,"
            f"eq=brightness=-0.10:saturation=1.15[lbb];"
            f"[lf]scale={W}:{H}:force_original_aspect_ratio=decrease[lff];"
            f"[lbb][lff]overlay=(W-w)/2:(H-h)/2[{out}]")


def _inputs(source: Path, pieces: list[tuple[float, float]]) -> list[str]:
    args: list[str] = []
    for a, b in pieces:
        args += ["-ss", f"{a:.3f}", "-t", f"{b - a:.3f}", "-i", str(source)]
    return args


def _concat_graph(pieces: list[tuple[float, float]], video: bool) -> str:
    parts = []
    for i, (a, b) in enumerate(pieces):
        d = b - a
        fade = f"afade=t=in:d=0.02,afade=t=out:st={max(d - 0.03, 0):.3f}:d=0.03"
        if video:
            parts.append(f"[{i}:v:0]setpts=PTS-STARTPTS,fps=30,setsar=1[v{i}]")
        parts.append(f"[{i}:a:0]asetpts=PTS-STARTPTS,aresample=48000,{fade}[a{i}]")
    n = len(pieces)
    streams = "".join((f"[v{i}][a{i}]" if video else f"[a{i}]") for i in range(n))
    parts.append(f"{streams}concat=n={n}:v={1 if video else 0}:a=1" + ("[vc][ac]" if video else "[ac]"))
    return ";".join(parts)


def measure_loudness(source: Path, pieces: list[tuple[float, float]]) -> dict:
    graph = _concat_graph(pieces, video=False) + (
        f";[ac]loudnorm=I={TARGET_LUFS}:TP={TARGET_TP}:LRA={TARGET_LRA}:print_format=json[aout]")
    proc = ff.ffmpeg(*_inputs(source, pieces), "-filter_complex", graph, "-map", "[aout]", "-f", "null", "-")
    match = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr, re.S)
    if not match:
        raise ff.FFError("No se pudo medir el volumen")
    return json.loads(match.group(0))


def encoder_args(use_nvenc: bool) -> list[str]:
    if use_nvenc:
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-b:v", "10M", "-maxrate", "12M",
                "-bufsize", "20M", "-profile:v", "high"]
    return ["-c:v", "libx264", "-preset", "medium", "-b:v", "10M", "-maxrate", "12M", "-bufsize", "20M",
            "-profile:v", "high"]


def render_clip(source: Path, plan: RenderPlan, tpl: Template, out: Path, *, use_nvenc: bool | None = None,
                loudness: dict | None = None, screen_text: str | None = None) -> Path:
    if not plan.pieces:
        raise ValueError("El clip no tiene tramos")
    use_nvenc = ff.has_nvenc() if use_nvenc is None else use_nvenc
    m = loudness or measure_loudness(source, plan.pieces)
    norm = (f"loudnorm=I={TARGET_LUFS}:TP={TARGET_TP}:LRA={TARGET_LRA}:measured_I={m['input_i']}:"
            f"measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:"
            f"offset={m['target_offset']}:linear=true,aresample=48000")
    with tempfile.TemporaryDirectory(prefix="cf-render-") as tmp:
        work = Path(tmp)
        (work / "subs.ass").write_text(build_ass(plan.words, tpl, screen_text, plan.duration), encoding="utf-8")
        shutil.copytree(FONTS_DIR, work / "fonts", ignore=shutil.ignore_patterns("*.txt"))
        graph = (_concat_graph(plan.pieces, video=True) + ";" + layout_filter(tpl, "vc", "vl")
                 + ";[vl]format=yuv420p,ass=subs.ass:fontsdir=fonts[vout];[ac]" + norm + "[aout]")
        tmp_out = work / "out.mp4"
        # cwd=work: el filtro ass recibe rutas relativas (evita escapar "C:\" en Windows).
        args = [*_inputs(source.resolve(), plan.pieces), "-filter_complex", graph,
                "-map", "[vout]", "-map", "[aout]", *encoder_args(use_nvenc),
                "-pix_fmt", "yuv420p", "-r", "30", "-g", "60", "-fps_mode", "cfr",
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart", "-y", str(tmp_out.name)]
        ff.ffmpeg(*args, cwd=work)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp_out), out)
    return out


def render_cover(clip_video: Path, at: float, title: str, tpl: Template, out: Path) -> Path:
    """Portada 1080x1920 (JPG) con el título arriba, dentro de la zona segura."""
    with tempfile.TemporaryDirectory(prefix="cf-cover-") as tmp:
        work = Path(tmp)
        (work / "title.ass").write_text(build_title_ass(title, tpl), encoding="utf-8")
        shutil.copytree(FONTS_DIR, work / "fonts", ignore=shutil.ignore_patterns("*.txt"))
        ff.ffmpeg("-ss", f"{max(at, 0):.2f}", "-i", str(clip_video.resolve()), "-frames:v", "1",
                  "-vf", "eq=contrast=1.08:saturation=1.2,ass=title.ass:fontsdir=fonts",
                  "-q:v", "2", "-y", "cover.jpg", cwd=work)
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(work / "cover.jpg"), out)
    return out
