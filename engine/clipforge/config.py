"""Configuración del motor.

El host está fijado a 127.0.0.1: el motor nunca escucha en la red. El acceso
desde el móvil se hará con Tailscale (tailscale serve), no abriendo puertos.
"""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def default_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "ClipForge"
    return Path.home() / ".clipforge"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CLIPFORGE_", extra="ignore")

    data_dir: Path = Field(default_factory=default_data_dir)
    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1024, le=65535)
    # Rebote https local para el inicio de sesión de Meta (exige https en la redirección).
    https_bounce_port: int = Field(default=8766, ge=1024, le=65535)
    # Modo ensayo: todo corre igual, pero nada se publica de verdad.
    dry_run: bool = True
    # Espacio mínimo libre en disco antes de frenar renders y descargas.
    min_free_disk_gb: float = Field(default=20.0, ge=1.0)
    # Nombres de host aceptados en la cabecera Host (defensa contra DNS rebinding).
    # Para el móvil se añade el nombre de Fenrir en Tailscale, p. ej. "fenrir.tu-red.ts.net".
    allowed_hosts: list[str] = Field(default_factory=lambda: ["127.0.0.1", "localhost"])
    allowed_origins: list[str] = Field(
        default_factory=lambda: [
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "tauri://localhost",
            "http://tauri.localhost",
        ]
    )

    # Carpeta con el dashboard ya compilado (apps/dashboard/build).
    dashboard_dir: Path | None = Field(
        default_factory=lambda: Path(__file__).resolve().parents[2] / "apps" / "dashboard" / "build"
    )

    # Modelos de IA locales (fuera de AppData para evitar la virtualización de Windows).
    models_dir: Path = Field(
        default_factory=lambda: Path(__file__).resolve().parents[2] / "models"
    )
    whisper_model: str = "large-v3-turbo"
    # Ollama local (solo en esta máquina).
    ollama_url: str = "http://127.0.0.1:11434"
    llm_model: str = "qwen3:8b"
    vision_model: str = "qwen3-vl:8b"
    # MCP oficial de Clipeamos (solo lectura: campañas, briefs, clips y ganancias).
    clipeamos_mcp_url: str = "https://mcp.clipeamos.com/mcp"
    # Tamaño máximo de un video de origen descargado por enlace.
    max_source_gb: float = Field(default=8.0, ge=0.1)

    @field_validator("ollama_url")
    @classmethod
    def _ollama_local(cls, value: str) -> str:
        from urllib.parse import urlparse
        if urlparse(value).hostname not in LOOPBACK_HOSTS:
            raise ValueError("Ollama debe ser local (127.0.0.1)")
        return value.rstrip("/")

    @field_validator("host")
    @classmethod
    def _only_loopback(cls, value: str) -> str:
        if value not in LOOPBACK_HOSTS:
            raise ValueError("ClipForge solo escucha en la máquina local (127.0.0.1)")
        return value

    @property
    def db_path(self) -> Path:
        return self.data_dir / "clipforge.db"

    @property
    def keys_dir(self) -> Path:
        return self.data_dir / "keys"

    @property
    def session_file(self) -> Path:
        return self.data_dir / "session.token"

    @property
    def inbox_dir(self) -> Path:
        """Carpeta donde limo deja videos propios o de campaña para importar."""
        return self.data_dir / "inbox"

    @property
    def media_dir(self) -> Path:
        return self.data_dir / "media"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.keys_dir, self.data_dir / "media", self.data_dir / "backups",
                     self.data_dir / "inbox", self.data_dir / "media" / "sources",
                     self.data_dir / "media" / "clips"):
            path.mkdir(parents=True, exist_ok=True)
