"""Inspector de formato: un clip puede cumplir las reglas y aun así salir mal.

Capas:
 1. Archivo  – resolución, fps constantes, códecs, bitrate, moov al inicio, peso, duración.
 2. Sonido   – volumen integrado (-14 LUFS), picos, silencios al principio o al final.
 3. Imagen   – negro, congelado, subtítulos dentro de la zona segura, glifos/emojis en la fuente.
 4. Ojo final – Qwen3-VL mira fotogramas (si está instalado).
 5. Tras subir – la plataforma procesó el video (lo hace el publicador).

Cada problema dice si se puede corregir solo. El pipeline corrige hasta 2 veces; si
no, descarta el clip y avisa.
"""

from __future__ import annotations

import re
import struct
import tempfile
from dataclasses import asdict, dataclass, field
from fractions import Fraction
from pathlib import Path

from . import ff
from .render import FONTS_DIR, TARGET_LUFS, encoder_args
from .templates import H, SAFE_BOTTOM, SAFE_TOP, W, Template

MAX_BYTES = 300 * 1024 * 1024


@dataclass
class Issue:
    layer: str
    code: str
    message: str
    fix: str | None = None  # "reencode" | "trim" | "no_emojis" | None (no se arregla solo)


@dataclass
class Report:
    layers: dict[str, str] = field(default_factory=dict)  # capa → ok | fallo | omitido | pendiente
    issues: list[Issue] = field(default_factory=list)
    facts: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.issues

    @property
    def fixable(self) -> bool:
        return bool(self.issues) and all(i.fix for i in self.issues)

    def add(self, issue: Issue) -> None:
        self.issues.append(issue)
        self.layers[issue.layer] = "fallo"

    def to_dict(self) -> dict:
        return {"ok": self.ok, "layers": self.layers, "facts": self.facts,
                "issues": [asdict(i) for i in self.issues]}


# ---------- Capa 1: archivo ----------

def moov_before_mdat(path: Path) -> bool:
    """Recorre los átomos de primer nivel del MP4: 'moov' debe ir antes de 'mdat' (+faststart)."""
    with path.open("rb") as fh:
        pos, size_total = 0, path.stat().st_size
        while pos < size_total:
            fh.seek(pos)
            header = fh.read(16)
            if len(header) < 8:
                return False
            size, kind = struct.unpack(">I4s", header[:8])
            if size == 1:
                size = struct.unpack(">Q", header[8:16])[0]
            elif size == 0:
                size = size_total - pos
            if kind == b"moov":
                return True
            if kind == b"mdat":
                return False
            if size < 8:
                return False
            pos += size
    return False


def check_file(path: Path, tpl: Template, expected: float | None, rep: Report) -> None:
    rep.layers["archivo"] = "ok"
    data = ff.probe_json(path)
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = data.get("format", {})
    size = int(fmt.get("size", path.stat().st_size))
    dur = float(fmt.get("duration", 0) or 0)
    rep.facts.update(size_mb=round(size / 1048576, 1), duration=round(dur, 2))
    if v is None:
        rep.add(Issue("archivo", "no_video", "El archivo no tiene video"))
        return
    w, h = int(v.get("width", 0)), int(v.get("height", 0))
    rate = Fraction(v.get("r_frame_rate", "0/1"))
    avg = Fraction(v.get("avg_frame_rate", "0/1") or "0/1")
    fps = float(avg) if avg else float(rate)
    bitrate = int(fmt.get("bit_rate", 0) or 0)
    rep.facts.update(resolution=f"{w}x{h}", fps=round(fps, 2), video_codec=v.get("codec_name"),
                     pix_fmt=v.get("pix_fmt"), bitrate_mbps=round(bitrate / 1e6, 2))
    if (w, h) != (W, H):
        rep.add(Issue("archivo", "resolution", f"Resolución {w}x{h}; debe ser {W}x{H}", "reencode"))
    if v.get("codec_name") != "h264":
        rep.add(Issue("archivo", "codec", f"Códec {v.get('codec_name')}; debe ser H.264", "reencode"))
    if v.get("pix_fmt") != "yuv420p":
        rep.add(Issue("archivo", "pix_fmt", f"Formato de color {v.get('pix_fmt')}; debe ser yuv420p", "reencode"))
    if not 23.5 <= fps <= 60.5 or (avg and rate and abs(float(avg) - float(rate)) > 0.5):
        rep.add(Issue("archivo", "fps", f"Fotogramas por segundo irregulares ({fps:.2f})", "reencode"))
    if bitrate and not 4e6 <= bitrate <= 14e6:
        rep.add(Issue("archivo", "bitrate", f"Bitrate {bitrate / 1e6:.1f} Mbps fuera de 4–14", "reencode"))
    if size > MAX_BYTES:
        rep.add(Issue("archivo", "size", f"Pesa {size / 1048576:.0f} MB; máximo 300", "reencode"))
    if not moov_before_mdat(path):
        rep.add(Issue("archivo", "faststart", "El índice (moov) no está al inicio", "reencode"))
    if a is None:
        rep.add(Issue("archivo", "no_audio", "El clip no tiene audio"))
    else:
        rep.facts.update(audio_codec=a.get("codec_name"), audio_rate=int(a.get("sample_rate", 0)))
        if a.get("codec_name") != "aac" or int(a.get("sample_rate", 0)) != 48000:
            rep.add(Issue("archivo", "audio_codec", "El audio debe ser AAC a 48 kHz", "reencode"))
    if dur > 180:
        rep.add(Issue("archivo", "too_long", f"Dura {dur:.0f} s; un Short dura como máximo 180", "trim"))
    if dur < 3:
        rep.add(Issue("archivo", "too_short", f"Dura {dur:.1f} s; mínimo 3"))
    if expected and abs(dur - expected) > 1.5:
        rep.add(Issue("archivo", "duration_mismatch",
                      f"Dura {dur:.1f} s y se esperaban {expected:.1f} s (cortes perdidos)"))


# ---------- Capa 2: sonido ----------

def check_audio(path: Path, rep: Report) -> None:
    rep.layers["sonido"] = "ok"
    proc = ff.ffmpeg("-i", str(path), "-vn", "-af", "ebur128=peak=true,silencedetect=n=-45dB:d=1.0",
                     "-f", "null", "-")
    err = proc.stderr
    summary = err[err.rfind("Summary:"):] if "Summary:" in err else err
    i_match = re.search(r"I:\s+(-?[0-9.]+|-inf) LUFS", summary)
    p_match = re.search(r"Peak:\s+(-?[0-9.]+|-inf) dBFS", summary)
    lufs = float(i_match.group(1)) if i_match and i_match.group(1) != "-inf" else -99.0
    peak = float(p_match.group(1)) if p_match and p_match.group(1) != "-inf" else -99.0
    rep.facts.update(lufs=round(lufs, 1), true_peak=round(peak, 1))
    if lufs < -60:
        rep.add(Issue("sonido", "silent", "El clip está en silencio"))
        return
    if abs(lufs - TARGET_LUFS) > 2.0:
        rep.add(Issue("sonido", "loudness", f"Volumen {lufs:.1f} LUFS; objetivo {TARGET_LUFS:.0f}", "reencode"))
    if peak > -0.3:
        rep.add(Issue("sonido", "clipping", f"Picos a {peak:.1f} dBFS: puede saturar", "reencode"))
    dur = rep.facts.get("duration") or 0
    for m in re.finditer(r"silence_start:\s*(-?[0-9.]+)", err):
        start = float(m.group(1))
        end_m = re.search(rf"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", err[m.end():])
        end = float(end_m.group(1)) if end_m else dur
        if start <= 0.05:
            rep.add(Issue("sonido", "silence_start", f"Empieza con {end:.1f} s de silencio", "trim"))
            rep.facts["trim_start"] = round(end - 0.1, 2)
        elif dur and end >= dur - 0.1:
            rep.add(Issue("sonido", "silence_end", f"Termina con {dur - start:.1f} s de silencio", "trim"))
            rep.facts["trim_end"] = round(start + 0.2, 2)


# ---------- Capa 3: imagen ----------

_COVERAGE: dict[str, set[int]] = {}


def font_coverage() -> set[int]:
    if "all" not in _COVERAGE:
        from fontTools.ttLib import TTFont
        cps: set[int] = set()
        for font in FONTS_DIR.glob("*.ttf"):
            cps |= set(TTFont(font, lazy=True).getBestCmap())
        _COVERAGE["all"] = cps
    return _COVERAGE["all"]


def missing_glyphs(text: str) -> list[str]:
    try:
        cov = font_coverage()
    except Exception:  # noqa: BLE001 - sin fontTools no se puede comprobar
        return []
    ignore = {0x200D, 0xFE0F, 0xFE0E, 0x20, 0x0A}
    out = []
    for ch in set(text):
        cp = ord(ch)
        if cp not in ignore and cp not in cov and not (0x1F3FB <= cp <= 0x1F3FF):
            out.append(ch)
    return sorted(out)


def check_image(path: Path, tpl: Template, subtitle_text: str, rep: Report) -> None:
    rep.layers["imagen"] = "ok"
    proc = ff.ffmpeg("-i", str(path), "-an", "-vf",
                     "scale=270:-2,blackdetect=d=0.5:pix_th=0.10,freezedetect=n=0.003:d=2.5",
                     "-f", "null", "-")
    black = [float(x) for x in re.findall(r"black_duration:\s*([0-9.]+)", proc.stderr)]
    frozen = [float(x) for x in re.findall(r"freeze_duration:\s*([0-9.]+)", proc.stderr)]
    if black and sum(black) >= 0.5:
        rep.add(Issue("imagen", "black", f"Hay {sum(black):.1f} s de pantalla negra"))
    if frozen and max(frozen) >= 2.5:
        rep.add(Issue("imagen", "frozen", f"La imagen se congela {max(frozen):.1f} s"))
    # Zona segura: dos líneas de subtítulo alrededor de subtitle_y deben caber.
    half = tpl.font_size * 1.25
    if tpl.subtitle_y - half < SAFE_TOP or tpl.subtitle_y + half > H - SAFE_BOTTOM:
        rep.add(Issue("imagen", "safe_zone", "Los subtítulos caen fuera de la zona segura"))
    missing = missing_glyphs(subtitle_text.upper() if tpl.uppercase else subtitle_text)
    if missing:
        rep.add(Issue("imagen", "glyphs", f"Caracteres que se verían como cuadros: {' '.join(missing[:8])}",
                      "no_emojis"))


# ---------- Capa 4: ojo final ----------

def extract_frames(path: Path, duration: float, work: Path, n: int = 3) -> list[Path]:
    frames = []
    for i in range(n):
        at = duration * (i + 1) / (n + 1)
        out = work / f"f{i}.jpg"
        ff.ffmpeg("-ss", f"{at:.2f}", "-i", str(path), "-frames:v", "1", "-vf", "scale=540:-2",
                  "-q:v", "4", "-y", str(out))
        frames.append(out)
    return frames


async def check_vision(path: Path, rep: Report, ai, context: str) -> None:
    if ai is None or not await ai.available(ai.vision_model):
        rep.layers["ojo_final"] = "omitido"
        return
    with tempfile.TemporaryDirectory(prefix="cf-eye-") as tmp:
        frames = extract_frames(path, float(rep.facts.get("duration") or 10), Path(tmp))
        result = await ai.review_frames(frames, context)
    if result is None:
        rep.layers["ojo_final"] = "omitido"
        return
    rep.layers["ojo_final"] = "ok"
    for issue in result["issues"]:
        rep.add(Issue("ojo_final", "vision", issue))


async def inspect(path: Path, tpl: Template, *, subtitle_text: str = "", expected: float | None = None,
                  ai=None, context: str = "") -> Report:
    rep = Report()
    check_file(path, tpl, expected, rep)
    if rep.layers.get("archivo") == "fallo" and any(i.code == "no_video" for i in rep.issues):
        return rep
    check_audio(path, rep)
    check_image(path, tpl, subtitle_text, rep)
    await check_vision(path, rep, ai, context)
    rep.layers["tras_subir"] = "pendiente"
    return rep


# ---------- Corrección automática ----------

def fix_file(path: Path, rep: Report, out: Path, use_nvenc: bool = False) -> Path:
    """Re-codifica con los parámetros estándar, normaliza volumen y recorta silencios o exceso."""
    start = float(rep.facts.get("trim_start", 0) or 0)
    dur = float(rep.facts.get("duration") or 0)
    end = float(rep.facts.get("trim_end", 0) or 0) or dur
    end = min(end, start + 179.5)
    trim = ["-ss", f"{start:.2f}", "-to", f"{end:.2f}"] if (start or end < dur) else []
    vf = (f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,"
          "setsar=1,fps=30,format=yuv420p")
    af = f"loudnorm=I={TARGET_LUFS}:TP=-1.5:LRA=11,aresample=48000"
    tmp = out.with_suffix(".fix.mp4")
    ff.ffmpeg(*trim, "-i", str(path), "-vf", vf, "-af", af, *encoder_args(use_nvenc), "-pix_fmt", "yuv420p",
              "-r", "30", "-g", "60", "-fps_mode", "cfr", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
              "-ac", "2", "-movflags", "+faststart", "-y", str(tmp))
    tmp.replace(out)
    return out
