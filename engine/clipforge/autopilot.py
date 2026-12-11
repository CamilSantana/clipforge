"""Autopiloto (fase 4): decide qué clip sale, en qué cuenta, para qué campaña y a qué hora.

Cada 10 minutos:
 1. Freno automático: si algo huele mal (fallos seguidos, cuentas caídas, disco lleno,
    demasiados clips descartados), no publica y avisa una vez.
 2. Reciclaje: si quedan pocos clips listos, edita los mejores candidatos pendientes.
 3. Asignador de cupos: para cada cuenta con cupo libre hoy, elige el mejor par
    (clip, campaña) por valor esperado = puntaje del clip × ganancia esperada por clip,
    que cumpla el brief (cumplidor de reglas) y el idioma de la cuenta.
 4. Hora de oro + ritmo seguro: programa la publicación en la siguiente ventana buena
    de la audiencia, separada como mínimo min_gap_minutes de la anterior, con cupo de
    calentamiento para cuentas nuevas.
 5. Doble apuesta: un clip muy bueno (≥ 85) puede salir en dos cuentas del mismo idioma
    con título distinto.
Todo respeta el modo ensayo: mientras esté activo, las publicaciones son simuladas.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select

from .audit import record
from .campaigns import radar
from .campaigns.manual import manual_pending
from .campaigns.compliance import check
from .campaigns.rules import Rules
from .state import AppState
from .storage.models import Account, BudgetSnapshot, Campaign, Clip, Job, Publication, SourceVideo
from .storage.secrets_repo import get_secret, put_secret

log = logging.getLogger("clipforge.autopilot")

AUDIENCE_TZ = {"es": "America/Santo_Domingo", "en": "America/New_York"}
# Ventanas de hora local de la audiencia (inicio, fin) en las que más se ve contenido corto.
GOLDEN = [(12, 14), (18, 22)]
DOUBLE_BET_SCORE = 85
# Escalonado entre cuentas: nunca dos publicaciones de la misma plataforma a menos de
# PLATFORM_GAP minutos (evita ráfagas contra la API y que parezca una red de bots), más un
# desfase fijo por cuenta de 0 a JITTER_MAX minutos para que cada cuenta tenga "su" hora.
PLATFORM_GAP = timedelta(minutes=6)
JITTER_MAX = 11


def publisher_ready(state: AppState, platform: str) -> bool:
    if platform == "youtube":
        return True
    if platform == "instagram":  # necesita el hosting temporal en R2
        from .publishing import r2_config
        return r2_config(state) is not None
    return False
MIN_READY = 3
DEFAULTS = {"enabled": True, "min_score": 55, "warmup_days": 14, "brake_failures": 3, "max_discard_rate": 0.6}


@dataclass
class Brake:
    on: bool
    reasons: list[str]


def load_config(state: AppState) -> dict:
    with state.sessions() as db:
        raw = get_secret(db, state.vault, "app:autopilot", "config")
    return {**DEFAULTS, **(json.loads(raw) if raw else {})}


def save_config(state: AppState, config: dict) -> dict:
    clean = {k: config[k] for k in DEFAULTS if k in config}
    merged = {**load_config(state), **clean}
    with state.sessions.begin() as db:
        put_secret(db, state.vault, "app:autopilot", "config", json.dumps(merged))
    return merged


def _aware(dt: datetime | None) -> datetime | None:
    return None if dt is None else (dt if dt.tzinfo else dt.replace(tzinfo=UTC))


# ---------- freno ----------

def check_brake(state: AppState, config: dict, now: datetime) -> Brake:
    reasons: list[str] = []
    with state.sessions() as db:
        recent = db.scalars(select(Publication).where(Publication.auto.is_(True))
                            .order_by(Publication.id.desc()).limit(config["brake_failures"])).all()
        if len(recent) >= config["brake_failures"] and all(p.status == "failed" for p in recent):
            reasons.append(f"Las últimas {len(recent)} publicaciones automáticas fallaron")
        dead = db.scalar(select(func.count()).select_from(Job).where(
            Job.status == "dead", Job.kind == "publish", Job.finished_at >= now - timedelta(hours=24))) or 0
        if dead >= config["brake_failures"]:
            reasons.append(f"{dead} publicaciones murieron en 24 h")
        last = db.scalars(select(Clip).where(Clip.status.in_(["ready", "discarded", "published"]))
                          .order_by(Clip.id.desc()).limit(10)).all()
        if len(last) >= 10:
            rate = sum(c.status == "discarded" for c in last) / len(last)
            if rate > config["max_discard_rate"]:
                reasons.append(f"El inspector descartó {rate:.0%} de los últimos clips")
    if state.worker.free_disk_gb() < state.settings.min_free_disk_gb:
        reasons.append("Poco espacio en disco")
    return Brake(bool(reasons), reasons)


# ---------- horarios ----------

def warmup_cap(account: Account, config: dict, now: datetime) -> int:
    age = (now - (_aware(account.created_at) or now)).days
    if age >= config["warmup_days"]:
        return account.daily_cap
    return max(1, min(account.daily_cap, 1 + age // 3))


def next_golden_slot(after: datetime, language: str) -> datetime:
    tz = ZoneInfo(AUDIENCE_TZ.get(language, AUDIENCE_TZ["es"]))
    local = after.astimezone(tz)
    for day in range(0, 3):
        base = (local + timedelta(days=day)).replace(minute=0, second=0, microsecond=0)
        for start, end in GOLDEN:
            win_start = base.replace(hour=start)
            win_end = base.replace(hour=end)
            if local < win_end:
                return max(local, win_start).astimezone(UTC)
    return after


def spread_slot(slot: datetime, busy: list[datetime], language: str) -> datetime:
    """Mueve el slot hasta que quede a ≥ PLATFORM_GAP de las demás publicaciones de la plataforma."""
    for _ in range(500):
        clash = [t for t in busy if abs((t - slot).total_seconds()) < PLATFORM_GAP.total_seconds()]
        if not clash:
            return slot
        bumped = max(clash) + PLATFORM_GAP
        slot = next_golden_slot(bumped, language)  # si se sale de la ventana, salta a la siguiente
    return slot


def day_bounds(now: datetime, language: str) -> tuple[datetime, datetime]:
    tz = ZoneInfo(AUDIENCE_TZ.get(language, AUDIENCE_TZ["es"]))
    local = now.astimezone(tz).replace(hour=0, minute=0, second=0, microsecond=0)
    return local.astimezone(UTC), (local + timedelta(days=1)).astimezone(UTC)


# ---------- asignación ----------

def title_variant(title: str, n: int) -> str:
    """Título distinto para la doble apuesta (evita contenido idéntico entre cuentas)."""
    if n == 0:
        return title
    t = title.rstrip(".!?… ")
    variants = [f"{t} 😳", f"Nadie esperaba esto: {t[:80]}", f"{t} (final)"]
    return variants[(n - 1) % len(variants)][:100]


def _campaign_values(db, mine: set[str]) -> dict[int, dict]:
    out = {}
    medians = radar.median_views(db)  # tus vistas reales; 1.100 mientras no haya datos
    for c in db.scalars(select(Campaign).where(Campaign.status == "active")):
        snaps = [(s.at, s.spent) for s in db.scalars(select(BudgetSnapshot).where(BudgetSnapshot.campaign_id == c.id))]
        data = {"status": c.status, "platforms": c.platforms, "cpm": c.cpm, "max_per_clip": c.max_per_clip,
                "min_views": c.min_views, "budget_total": c.budget_total, "budget_spent": c.budget_spent,
                "deadline": c.deadline, "rules": c.rules}
        out[c.id] = {"campaign": c, "rank": radar.rank_campaign(data, medians, mine, snaps)}
    return out


def plan(state: AppState, now: datetime | None = None, config: dict | None = None) -> list[dict]:
    now = now or datetime.now(UTC)
    config = config or load_config(state)
    decisions: list[dict] = []
    with state.sessions() as db:
        accounts = db.scalars(select(Account).where(Account.status == "active", Account.autopilot.is_(True))).all()
        mine = {a.platform for a in accounts}
        camps = _campaign_values(db, mine)
        ready = [c for c in db.scalars(select(Clip).where(Clip.status.in_(["ready", "published"]),
                                                          Clip.score >= config["min_score"])
                                       .order_by(Clip.score.desc()))
                 if c.status == "ready" or c.score >= DOUBLE_BET_SCORE]
        sources = {s.id: s for s in db.scalars(select(SourceVideo))}
        busy: dict[str, list[datetime]] = {}
        for p, plat in db.execute(select(Publication, Account.platform)
                                  .join(Account, Publication.account_id == Account.id)
                                  .where(Publication.status == "pending", Publication.scheduled_at.is_not(None),
                                         Publication.scheduled_at >= now - PLATFORM_GAP)).all():
            busy.setdefault(plat, []).append(_aware(p.scheduled_at))
        taken: dict[int, list[int]] = {}
        for p in db.scalars(select(Publication).where(Publication.clip_id.is_not(None),
                                                      Publication.status != "failed")):
            taken.setdefault(p.clip_id, []).append(p.account_id)
        from .campaigns.topics import account_accepts
        assigned = {a.topic for a in accounts if a.topic}
        for acc in accounts:
            if not publisher_ready(state, acc.platform) and not state.settings.dry_run:
                continue  # p. ej. Instagram hasta tener el hosting temporal en R2
            lang = acc.language or "es"
            start, end = day_bounds(now, lang)
            pubs_today = db.scalars(select(Publication).where(
                Publication.account_id == acc.id, Publication.status != "failed",
                func.coalesce(Publication.scheduled_at, Publication.created_at) >= start,
                func.coalesce(Publication.scheduled_at, Publication.created_at) < end)).all()
            cap = warmup_cap(acc, config, now)
            if len(pubs_today) >= cap:
                continue
            last = db.scalar(select(func.max(func.coalesce(Publication.scheduled_at, Publication.created_at)))
                             .where(Publication.account_id == acc.id, Publication.status != "failed"))
            earliest = max(now, (_aware(last) + timedelta(minutes=acc.min_gap_minutes)) if last else now)
            slot = next_golden_slot(earliest, lang)
            slot += timedelta(minutes=(acc.id * 7) % (JITTER_MAX + 1))  # "su" minuto dentro de la ventana
            slot = spread_slot(slot, busy.get(acc.platform, []), lang)
            if slot >= end + timedelta(hours=6):
                continue  # la siguiente ventana es mañana: se decide en otra vuelta
            fmt = "short" if acc.platform == "youtube" else "reel"
            best = None
            for clip in ready:
                owners = taken.get(clip.id, [])
                if acc.id in owners:
                    continue
                if owners and (clip.score < DOUBLE_BET_SCORE or len(owners) >= 2):
                    continue
                src = sources.get(clip.source_id)
                clip_lang = (clip.score_detail or {}).get("lang") or (src.language if src else None) or "es"
                if clip_lang != lang:
                    continue  # las cuentas en inglés reciben la versión traducida del clip
                duration = float((clip.score_detail or {}).get("duration") or clip.end - clip.start)
                def _ready(cid: int, has_material: bool = False) -> bool:
                    # Unida y sin tareas manuales pendientes (limo marca "Ya las hice").
                    v = camps.get(cid)
                    return bool(v and v["campaign"].joined and not manual_pending(
                        v["campaign"].rules, v["campaign"].brief_text or "", has_material=has_material))
                def _topic_ok(cid: int) -> bool:  # cada canal solo publica campañas de su tema
                    v = camps.get(cid)
                    return bool(v) and account_accepts(acc.topic, v["campaign"].topic, assigned)
                if src and src.campaign_id:
                    if not _ready(src.campaign_id, has_material=True) or not _topic_ok(src.campaign_id):
                        continue  # el material es de esa campaña: espera a que esté lista
                    options = [src.campaign_id]
                else:
                    options = [cid for cid, v in camps.items() if _ready(cid) and _topic_ok(cid)
                               and acc.platform in (v["campaign"].platforms or [])]
                    if acc.topic and not options:
                        continue  # un canal con tema no publica clips sueltos de otros temas
                for cid in options or [None]:
                    value_campaign = 0.01  # sin campaña: vale por el crecimiento de la cuenta
                    title, description = title_variant(clip.title, len(owners)), ""
                    if cid is not None and cid in camps:
                        camp = camps[cid]["campaign"]
                        v = check(Rules.from_dict(camp.rules), platform=acc.platform, fmt=fmt, duration=duration,
                                  title=title, description=description, account_language=lang,
                                  campaign_language=camp.language)
                        if not v.ok:
                            continue
                        title, description = v.title, v.description
                        plat = camps[cid]["rank"]["platforms"].get(acc.platform, {})
                        value_campaign = plat.get("expected", 0) * camps[cid]["rank"]["budget"]["factor"]
                    value = clip.score / 100 * max(value_campaign, 0.01)
                    if best is None or value > best["value"]:
                        best = {"clip_id": clip.id, "account_id": acc.id, "campaign_id": cid, "title": title,
                                "description": description, "format": fmt, "slot": slot, "value": round(value, 4),
                                "double_bet": bool(owners)}
            if best:
                busy.setdefault(acc.platform, []).append(best["slot"])
                taken.setdefault(best["clip_id"], []).append(acc.id)
                decisions.append(best)
    return decisions


async def tick(state: AppState, notify=None, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    config = load_config(state)
    if not config["enabled"] or state.worker.paused:
        return {"skipped": "autopiloto apagado o en pausa"}
    brake = check_brake(state, config, now)
    if brake.on:
        with state.sessions.begin() as db:
            last = get_secret(db, state.vault, "app:autopilot", "brake")
            if last != "; ".join(brake.reasons):
                put_secret(db, state.vault, "app:autopilot", "brake", "; ".join(brake.reasons))
                record(db, "autopilot", "autopilot.brake", reasons=brake.reasons)
                fire = True
            else:
                fire = False
        if fire and notify:
            await notify("ClipForge frenó el autopiloto: " + "; ".join(brake.reasons))
        return {"brake": brake.reasons}
    with state.sessions.begin() as db:
        put_secret(db, state.vault, "app:autopilot", "brake", "")
        ready = db.scalar(select(func.count()).select_from(Clip).where(Clip.status == "ready")) or 0
        refill = []
        if ready < MIN_READY:
            for c in db.scalars(select(Clip).where(Clip.status == "candidate", Clip.score >= config["min_score"])
                                .order_by(Clip.score.desc()).limit(MIN_READY - ready)):
                c.status = "rendering"
                refill.append(c.id)
    for cid in refill:
        state.queue.enqueue("render", {"clip_id": cid}, resource="cpu", max_attempts=3)
    translations = queue_translations(state)
    decisions = plan(state, now, config)
    created = []
    for d in decisions:
        with state.sessions.begin() as db:
            clip = db.get(Clip, d["clip_id"])
            pub = Publication(account_id=d["account_id"], title=d["title"], description=d["description"],
                              video_path=clip.video_path, format=d["format"], dry_run=state.settings.dry_run,
                              clip_id=d["clip_id"], campaign_id=d["campaign_id"], scheduled_at=d["slot"], auto=True)
            db.add(pub)
            db.flush()
            record(db, "autopilot", "autopilot.scheduled", publication_id=pub.id, clip_id=d["clip_id"],
                   account_id=d["account_id"], campaign_id=d["campaign_id"], at=d["slot"].isoformat(),
                   value=d["value"], double_bet=d["double_bet"])
            pub_id = pub.id
        delay = max(timedelta(), d["slot"] - now)
        state.queue.enqueue("publish", {"publication_id": pub_id}, resource="net", delay=delay)
        created.append(pub_id)
    return {"scheduled": created, "refill": refill, "translations": translations}


TRANSLATE_SCORE = 75


def queue_translations(state: AppState, limit: int = 2) -> list[int]:
    """Si hay cuentas en inglés, prepara versiones traducidas de los mejores clips en español."""
    with state.sessions() as db:
        if not db.scalar(select(Account.id).where(Account.status == "active", Account.autopilot.is_(True),
                                                  Account.language == "en").limit(1)):
            return []
        done = {(c.score_detail or {}).get("translated_from") for c in db.scalars(select(Clip))}
        pending = {j.payload.get("clip_id") for j in db.scalars(select(Job).where(
            Job.kind == "translate_clip", Job.status.in_(["queued", "running", "failed"])))}
        out = []
        for c in db.scalars(select(Clip).where(Clip.status.in_(["ready", "published"]), Clip.score >= TRANSLATE_SCORE)
                            .order_by(Clip.score.desc())):
            if (c.score_detail or {}).get("lang") == "en" or c.id in done or c.id in pending:
                continue
            src = db.get(SourceVideo, c.source_id)
            if src and (src.language or "es") == "en":
                continue
            out.append(c.id)
            if len(out) >= limit:
                break
    for cid in out:
        state.queue.enqueue("translate_clip", {"clip_id": cid, "target": "en"}, resource="gpu", max_attempts=2)
    return out
