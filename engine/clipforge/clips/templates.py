"""Plantillas de edición. Cada campaña puede apuntar a una; el brief manda sobre los valores."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field

W, H = 1080, 1920
# Zona segura común de Shorts/Reels/TikTok (px en 1080x1920): ahí no tapan los botones.
SAFE_TOP, SAFE_BOTTOM, SAFE_RIGHT, SAFE_LEFT = 210, 310, 96, 60


@dataclass(frozen=True)
class Template:
    id: str
    name: str
    layout: str  # "blur" | "fill" | "split"
    min_len: float = 20
    max_len: float = 60
    # Subtítulos
    font: str = "ClipForge Sans"
    font_size: int = 88
    color: str = "FFFFFF"       # RGB
    highlight: str = "FFE14D"   # palabra activa
    outline: int = 6
    words_per_chunk: int = 3
    uppercase: bool = True
    subtitle_y: int = 1180      # centro vertical aproximado de los subtítulos
    allow_emojis: bool = True
    # Ritmo y gancho
    tighten: bool = True
    hook_first: bool = True
    # Layout "split": rectángulos relativos (x, y, w, h) de la cámara y del juego
    cam_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.3, 0.3)
    game_rect: tuple[float, float, float, float] = (0.2, 0.0, 0.6, 1.0)
    notes: str = ""
    extra: dict = field(default_factory=dict)

    def public(self) -> dict:
        return asdict(self)


BUILTIN: dict[str, Template] = {
    t.id: t
    for t in [
        Template("blur", "Video centrado con fondo difuminado", "blur",
                 notes="Sirve para casi todo: podcasts, entrevistas, videos horizontales."),
        Template("fill", "Pantalla completa (recorte al centro)", "fill", subtitle_y=1250,
                 notes="Para videos donde la acción está en el centro."),
        Template("split", "Cámara arriba y juego abajo", "split", subtitle_y=960, font_size=70,
                 notes="Para streams de juegos con facecam. Ajusta cam_rect y game_rect al brief."),
    ]
}


def get_template(template_id: str) -> Template:
    return BUILTIN.get(template_id, BUILTIN["blur"])
