"""Tablas de la base de datos (SQLite ahora, PostgreSQL en servidor)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


class Device(Base):
    """Dispositivo con acceso a la API: escritorio (admin) o móvil (solo ver)."""

    __tablename__ = "devices"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scope: Mapped[str] = mapped_column(String(16))  # "admin" | "viewer"
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (UniqueConstraint("platform", "external_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(16))  # "youtube" | "instagram"
    external_id: Mapped[str] = mapped_column(String(128))
    handle: Mapped[str] = mapped_column(String(128))
    language: Mapped[str] = mapped_column(String(8), default="es")
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | needs_reauth | removed
    daily_cap: Mapped[int] = mapped_column(Integer, default=3)
    min_gap_minutes: Mapped[int] = mapped_column(Integer, default=180)  # ritmo seguro entre publicaciones
    autopilot: Mapped[bool] = mapped_column(Boolean, default=True)
    paused: Mapped[bool] = mapped_column(Boolean, default=False)  # pausa de limo: no sale nada, ni lo programado
    works_for: Mapped[str] = mapped_column(String(24), default="both")  # contentrewards | clipeamos | both
    topic: Mapped[str | None] = mapped_column(String(16), nullable=True)  # gaming | music | ... (campaigns.topics)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Secret(Base):
    """Secreto cifrado con AES-GCM; nunca se guarda en claro."""

    __tablename__ = "secrets"
    __table_args__ = (UniqueConstraint("owner", "kind"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(String(64))  # p. ej. "account:3" o "app:telegram"
    kind: Mapped[str] = mapped_column(String(32))  # p. ej. "refresh_token"
    blob: Mapped[bytes] = mapped_column(LargeBinary)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_claim", "status", "resource", "priority", "run_after"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(48))
    resource: Mapped[str] = mapped_column(String(16), default="cpu")  # "cpu" | "gpu" | "net"
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="queued")  # queued|running|done|failed|dead
    priority: Mapped[int] = mapped_column(Integer, default=100)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=5)
    run_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Publication(Base):
    __tablename__ = "publications"
    __table_args__ = (Index("ix_publications_account_status", "account_id", "status"),
                      Index("ix_publications_clip", "clip_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    video_path: Mapped[str] = mapped_column(Text)
    format: Mapped[str] = mapped_column(String(16), default="short")  # short | normal | reel
    status: Mapped[str] = mapped_column(String(16), default="pending")
    # pending | published | simulated | failed | cancelled (la quitó limo) | released (se soltó: clip libre)
    external_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    dry_run: Mapped[bool] = mapped_column(Boolean, default=True)
    clip_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    scheduled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Se marca justo antes de subir: si el motor se cae a mitad, se busca el video en el canal antes de repetir.
    upload_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    verified: Mapped[str | None] = mapped_column(String(16), nullable=True)  # ok | fallo | ensayo
    auto: Mapped[bool] = mapped_column(Boolean, default=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cr_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # ensayo | enviado | enviado_sin_confirmar | no_aparece | tarde | detenido | por_enviar (Clipeamos, a mano)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class AuditEvent(Base):
    """Registro encadenado: cada evento incluye el hash del anterior."""

    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    actor: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(64))
    detail: Mapped[dict] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)


class SourceVideo(Base):
    """Video de origen autorizado (propio, con permiso o material de campaña)."""

    __tablename__ = "sources"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # "file" | "url"
    origin: Mapped[str] = mapped_column(Text)  # nombre original o URL (sin credenciales)
    title: Mapped[str] = mapped_column(String(200), default="")
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    template: Mapped[str] = mapped_column(String(32), default="blur")
    campaign_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    path: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration: Mapped[float | None] = mapped_column(nullable=True)
    # imported → transcribed → analyzed | failed
    status: Mapped[str] = mapped_column(String(16), default="queued")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Clip(Base):
    __tablename__ = "clips"
    __table_args__ = (Index("ix_clips_status_score", "status", "score"), Index("ix_clips_source", "source_id"))
    id: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id"))
    start: Mapped[float] = mapped_column()
    end: Mapped[float] = mapped_column()
    score: Mapped[float] = mapped_column(default=0.0)
    score_detail: Mapped[dict] = mapped_column(JSON, default=dict)
    title: Mapped[str] = mapped_column(String(200), default="")
    text: Mapped[str] = mapped_column(Text, default="")
    template: Mapped[str] = mapped_column(String(32), default="blur")
    hook: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # gancho adelantado
    # candidate → rendering → inspecting → ready | discarded | published
    status: Mapped[str] = mapped_column(String(16), default="candidate")
    video_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    cover_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    inspection: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    fix_attempts: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Campaign(Base):
    """Campaña de pago por vistas (Clipeamos, Content Rewards o añadida a mano)."""

    __tablename__ = "campaigns"
    __table_args__ = (UniqueConstraint("source", "external_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    source: Mapped[str] = mapped_column(String(24))  # clipeamos | contentrewards | manual
    external_id: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(200))
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | paused | ended
    joined: Mapped[bool] = mapped_column(Boolean, default=False)
    platforms: Mapped[list] = mapped_column(JSON, default=list)
    cpm: Mapped[dict] = mapped_column(JSON, default=dict)  # {plataforma: USD por 1000 vistas}
    max_per_clip: Mapped[float | None] = mapped_column(nullable=True)
    min_views: Mapped[int | None] = mapped_column(Integer, nullable=True)
    budget_total: Mapped[float | None] = mapped_column(nullable=True)
    budget_spent: Mapped[float | None] = mapped_column(nullable=True)
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    countries_excluded: Mapped[list] = mapped_column(JSON, default=list)
    deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    brief_text: Mapped[str] = mapped_column(Text, default="")
    brief_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    topic: Mapped[str | None] = mapped_column(String(16), nullable=True)
    rules: Mapped[dict] = mapped_column(JSON, default=dict)
    raw: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class BudgetSnapshot(Base):
    """Presupuesto gastado en el tiempo: sirve para la 'carrera de presupuesto'."""

    __tablename__ = "budget_snapshots"
    __table_args__ = (Index("ix_budget_snapshots_campaign_at", "campaign_id", "at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int] = mapped_column(ForeignKey("campaigns.id"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    spent: Mapped[float] = mapped_column()


class Rejection(Base):
    """Clip rechazado por una campaña y el motivo: la app aprende de esto."""

    __tablename__ = "rejections"
    id: Mapped[int] = mapped_column(primary_key=True)
    campaign_id: Mapped[int | None] = mapped_column(ForeignKey("campaigns.id"), nullable=True)
    clip_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    reason: Mapped[str] = mapped_column(Text)
    rule: Mapped[str | None] = mapped_column(String(48), nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class StyleGene(Base):
    """ADN de estilo: rasgos de clips (propios o de tendencias) y su rendimiento."""

    __tablename__ = "style_genes"
    __table_args__ = (UniqueConstraint("gene", "value", "scope"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    gene: Mapped[str] = mapped_column(String(32))     # formato, emojis, gancho, duracion, hora, titulo...
    value: Mapped[str] = mapped_column(String(64))
    scope: Mapped[str] = mapped_column(String(64), default="global")  # global | nicho:<x> | campaña:<id>
    wins: Mapped[float] = mapped_column(default=1.0)   # Beta(a, b) para Thompson sampling
    losses: Mapped[float] = mapped_column(default=1.0)
    seen: Mapped[int] = mapped_column(Integer, default=0)  # veces visto en tendencias ajenas
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PublicationMetric(Base):
    """Foto de métricas de una publicación a 1 h, 24 h, 72 h y 7 días."""

    __tablename__ = "publication_metrics"
    __table_args__ = (Index("ix_publication_metrics_pub_at", "publication_id", "at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    publication_id: Mapped[int] = mapped_column(ForeignKey("publications.id"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    hours: Mapped[int] = mapped_column(Integer)
    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    avg_view_pct: Mapped[float | None] = mapped_column(nullable=True)  # retención media (YouTube Analytics)
    earnings: Mapped[float | None] = mapped_column(nullable=True)        # estimada según la campaña
