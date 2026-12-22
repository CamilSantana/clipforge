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
from .control import (BOTH, NOT_OUT, PLATFORMS, SOURCES, account_block, assigned_topics, load_control,
                      release_conflicts, release_stuck, source_allowed, works_for)
from .campaigns import radar
from .campaigns.manual import manual_pending
from .campaigns.compliance import check
from .campaigns.rules import Rules
from .state import AppState
from .storage.models import Account, Campaign, Clip, Job, Publication, SourceVideo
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
        # Solo cuentan las que ya terminaron (una programada no es ni éxito ni fallo) y las del último día:
        # sin ese límite, tres fallos dejaban el autopiloto frenado para siempre.
        recent = [p for p in db.scalars(select(Publication).where(
                      Publication.auto.is_(True), Publication.status.in_(["published", "simulated", "failed"]))
                      .order_by(Publication.id.desc()).limit(config["brake_failures"]))
                  if _aware(p.scheduled_at or p.created_at) >= now - timedelta(hours=24)]
        if len(recent) >= config["brake_failures"] and all(p.status == "failed" for p in recent):
            reasons.append(f"Las últimas {len(recent)} publicaciones automáticas fallaron")
        dead = db.scalar(select(func.count()).select_from(Job).where(
            Job.status == "dead", Job.kind == "publish", Job.finished_at >= now - timedelta(hours=24))) or 0
        if dead >= config["brake_failures"]:
            reasons.append(f"{dead} publicaciones murieron en 24 h")
        last = db.scalars(select(Clip).where(Clip.status.in_(["ready", "discarded", "published"]),
                                             Clip.created_at >= now - timedelta(days=3))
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
    snapshots = radar.recent_snapshots(db)
    for c in db.scalars(select(Campaign).where(Campaign.status == "active")):
        snaps = snapshots.get(c.id, [])
        data = {"status": c.status, "platforms": c.platforms, "cpm": c.cpm, "max_per_clip": c.max_per_clip,
                "min_views": c.min_views, "budget_total": c.budget_total, "budget_spent": c.budget_spent,
                "deadline": c.deadline, "rules": c.rules}
        out[c.id] = {"campaign": c, "rank": radar.rank_campaign(data, medians, mine, snaps)}
    return out


def _works_campaign(acc: Account, camp: Campaign, assigned: dict[str | None, set[str]], control: dict) -> bool:
    """¿La cuenta trabaja esta campaña? Por la web (Content Rewards / Clipeamos) y por el tema."""
    from .campaigns.topics import account_accepts
    source = camp.source if camp.source in SOURCES else None
    return source_allowed(control, acc, source) and account_accepts(acc.topic, camp.topic, assigned[source])


def plan(state: AppState, now: datetime | None = None, config: dict | None = None) -> list[dict]:
    now = now or datetime.now(UTC)
    config = config or load_config(state)
    decisions: list[dict] = []
    control = load_control(state)
    with state.sessions() as db:
        enabled = db.scalars(select(Account).where(Account.status == "active", Account.autopilot.is_(True))).all()
        accounts = [a for a in enabled if account_block(control, a) is None]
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
        vetoed: set[tuple[int, int]] = set()  # (clip, cuenta) que no se repite
        for p in db.scalars(select(Publication).where(Publication.clip_id.is_not(None))):
            if p.status not in NOT_OUT:
                taken.setdefault(p.clip_id, []).append(p.account_id)
            elif p.status == "cancelled" or (p.status == "failed" and p.upload_started_at):
                vetoed.add((p.clip_id, p.account_id))  # la quitó limo, o quizá sí llegó a subirse
        # Un canal en pausa conserva su tema: sus campañas esperan, no se van a los canales General.
        assigned = {src: assigned_topics(control, enabled, src) for src in (*SOURCES, None)}
        for acc in accounts:
            if not publisher_ready(state, acc.platform) and not state.settings.dry_run:
                continue  # p. ej. Instagram hasta tener el hosting temporal en R2
            lang = acc.language or "es"
            start, end = day_bounds(now, lang)
            pubs_today = db.scalars(select(Publication).where(
                Publication.account_id == acc.id, Publication.status.not_in(NOT_OUT),
                func.coalesce(Publication.scheduled_at, Publication.created_at) >= start,
                func.coalesce(Publication.scheduled_at, Publication.created_at) < end)).all()
            cap = warmup_cap(acc, config, now)
            if len(pubs_today) >= cap:
                continue
            last = db.scalar(select(func.max(func.coalesce(Publication.scheduled_at, Publication.created_at)))
                             .where(Publication.account_id == acc.id, Publication.status.not_in(NOT_OUT)))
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
                if acc.id in owners or (clip.id, acc.id) in vetoed:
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
                def _topic_ok(cid: int) -> bool:  # su tema y la web para la que trabaja la cuenta
                    v = camps.get(cid)
                    return bool(v) and _works_campaign(acc, v["campaign"], assigned, control)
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
    released = release_stuck(state, now)
    with state.sessions.begin() as db:
        released += release_conflicts(db, load_control(state), "autopilot")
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
                                .order_by(Clip.score.desc()).limit(50)):
                if not _source_on_disk(db.get(SourceVideo, c.source_id)):
                    continue
                c.status = "rendering"
                refill.append(c.id)
                if len(refill) >= MIN_READY - ready:
                    break
    for cid in refill:
        state.queue.enqueue("render", {"clip_id": cid}, resource="cpu", max_attempts=3)
    urgent = refill_starving(state, config, now)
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
    return {"scheduled": created, "refill": refill, "urgent_refill": urgent, "translations": translations,
            "released": released}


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


# ---------- tablero de cuentas y temas (para el dashboard) ----------

def _served(acc: Account, camps: list[Campaign], assigned: dict[str | None, set[str]], control: dict) -> list[Campaign]:
    return [c for c in camps if c.joined and acc.platform in (c.platforms or [])
            and _works_campaign(acc, c, assigned, control)]


def _account_totals(db) -> dict[int, dict]:
    """Por cuenta: publicados, vistas y ganancia estimada, en total y por web de campañas."""
    from .learning import estimate_earnings
    out: dict[int, dict] = {}
    rows = db.execute(select(Publication, Account.platform, Campaign)
                      .join(Account, Publication.account_id == Account.id)
                      .outerjoin(Campaign, Publication.campaign_id == Campaign.id)
                      .where(Publication.status == "published")).all()
    for pub, platform, camp in rows:
        earned = estimate_earnings(pub.views or 0, platform, camp) or 0.0
        total = out.setdefault(pub.account_id, {**_ZERO, "by_source": {}})
        for t in (total, total["by_source"].setdefault(camp.source if camp else "none", dict(_ZERO))):
            t["published"] += 1
            t["views"] += pub.views or 0
            t["earned"] = round(t["earned"] + earned, 2)
    return out


_ZERO = {"published": 0, "views": 0, "earned": 0.0}


def _summary(state: AppState, control: dict, accounts: list[dict], camps: list[Campaign]) -> dict:
    """Resumen por plataforma (dónde subimos) y por web de campañas (para quién)."""
    def add(rows: list[dict]) -> dict:
        return {k: round(sum(r[k] for r in rows), 2) for k in _ZERO}

    platforms = []
    for key, name in PLATFORMS.items():
        accs = [a for a in accounts if a["platform"] == key]
        platforms.append({"id": key, "name": name, "on": control["platforms"][key],
                          "ready": publisher_ready(state, key), "accounts": len(accs),
                          "working": sum(a["state"] in ("ok", "full") for a in accs),
                          "today": sum(a["today"] for a in accs),
                          "scheduled": sum(max(0, a["today_planned"] - a["today"]) for a in accs),
                          **add([a["totals"] for a in accs])})
    sources = []
    for key, name in SOURCES.items():
        sources.append({"id": key, "name": name, "on": control["sources"][key],
                        "accounts": sum(a["works_for"] in ("both", key) for a in accounts),
                        "campaigns": sum(c.joined and c.source == key for c in camps),
                        **add([a["totals"]["by_source"][key] for a in accounts if key in a["totals"]["by_source"]])})
    return {"platforms": platforms, "sources": sources}


def _clip_lang(clip: Clip, src: SourceVideo | None) -> str:
    return (clip.score_detail or {}).get("lang") or (src.language if src else None) or "es"


def accounts_board(state: AppState, now: datetime | None = None) -> dict:
    """Por cuenta: tema, campañas que publica, subidas de hoy / tope, próxima subida y si está parada.
    Por tema: cuentas, campañas y clips listos, para ver qué tema no está cubierto."""
    from .campaigns.topics import TOPICS
    now = now or datetime.now(UTC)
    config = load_config(state)
    control = load_control(state)
    out_accounts: list[dict] = []
    with state.sessions() as db:
        all_accounts = db.scalars(select(Account).where(Account.status != "removed").order_by(Account.id)).all()
        live = [a for a in all_accounts if a.status == "active" and a.autopilot]
        assigned = {src: assigned_topics(control, live, src) for src in (*SOURCES, None)}
        totals = _account_totals(db)
        camps = db.scalars(select(Campaign).where(Campaign.status == "active")).all()
        camp_by_id = {c.id: c for c in camps}
        pending_manual = {c.id for c in camps if c.joined and manual_pending(c.rules, c.brief_text or "",
                                                                              has_material=True)}
        sources = {s.id: s for s in db.scalars(select(SourceVideo))}
        ready = db.scalars(select(Clip).where(Clip.status == "ready", Clip.score >= config["min_score"])).all()
        pipeline = db.scalars(select(Clip).where(Clip.status.in_(["rendering", "inspecting"])
                                                 | ((Clip.status == "candidate") & (Clip.score >= config["min_score"])))).all()
        taken: dict[int, set[int]] = {}
        for p in db.scalars(select(Publication).where(Publication.clip_id.is_not(None),
                                                      Publication.status.not_in(NOT_OUT))):
            taken.setdefault(p.clip_id, set()).add(p.account_id)
        brake = check_brake(state, config, now)
        for acc in all_accounts:
            lang = acc.language or "es"
            start, end = day_bounds(now, lang)
            when = func.coalesce(Publication.scheduled_at, Publication.published_at, Publication.created_at)
            today = db.scalars(select(Publication).where(Publication.account_id == acc.id,
                                                         Publication.status.not_in(NOT_OUT),
                                                         when >= start, when < end)).all()
            done_today = sum(p.status in ("published", "simulated") for p in today)
            nxt = db.scalars(select(Publication).where(Publication.account_id == acc.id,
                                                       Publication.status == "pending")
                             .order_by(Publication.scheduled_at)).first()
            last = db.scalars(select(Publication).where(Publication.account_id == acc.id,
                                                        Publication.status.in_(["published", "simulated"]))
                              .order_by(Publication.published_at.desc())).first()
            cap = warmup_cap(acc, config, now)
            served = _served(acc, camps, assigned, control)
            usable = {c.id for c in served if c.id not in pending_manual}
            avail = 0
            for clip in ready:
                src = sources.get(clip.source_id)
                if acc.id in taken.get(clip.id, set()) or _clip_lang(clip, src) != lang:
                    continue
                if src and src.campaign_id in usable:
                    avail += 1
            # Estado en palabras: lo primero que explica por qué no sube.
            if acc.status != "active":
                state_, why = "off", "Cuenta desconectada: hay que volver a conectarla"
            elif control["paused"]:
                state_, why = "paused", "Todo está en pausa"
            elif block := account_block(control, acc):
                state_, why = "paused", block
            elif not served and not any(source_allowed(control, acc, s) for s in SOURCES):
                webs = [n for s, n in SOURCES.items() if works_for(acc) in (BOTH, s)]
                state_, why = "paused", (" y ".join(webs) + (" está apagado" if len(webs) == 1 else " están apagados")
                                         + " en el centro de control")
            elif not acc.autopilot:
                state_, why = "off", "Autopiloto apagado en esta cuenta"
            elif not publisher_ready(state, acc.platform):
                state_, why = "off", ("Instagram espera el almacenamiento R2 de Cloudflare (pendiente)"
                                      if acc.platform == "instagram" else "Esta plataforma aún no publica")
            elif brake.on:
                state_, why = "stopped", "Autopiloto frenado: " + "; ".join(brake.reasons)
            elif nxt is not None:
                state_, why = "ok", "Tiene su próximo clip listo y programado"
            elif len(today) >= cap:
                state_, why = "full", f"Ya hizo sus {cap} subidas de hoy"
            elif not served:
                only = SOURCES.get(works_for(acc))
                state_, why = "idle", "No hay campañas unidas de su tema" + (f" en {only}" if only else "")
            elif not usable:
                state_, why = "waiting", ("Esperando que marques \"Ya las hice\" en: "
                                          + ", ".join(c.name for c in served if c.id in pending_manual))
            elif avail == 0:
                in_work = sum(1 for c in pipeline if sources.get(c.source_id)
                              and sources[c.source_id].campaign_id in usable)
                state_, why = "starving", ("No hay clips listos de su tema: se están preparando" if in_work else
                                           "Ya se usó todo el material de " + ", ".join(c.name for c in served
                                                                                       if c.id in usable)
                                           + ": esperando material nuevo de la campaña")
            else:
                state_, why = "ok", "Esperando la próxima hora buena para programar"
            earliest = now
            if last and last.published_at:
                earliest = max(now, _aware(last.published_at) + timedelta(minutes=acc.min_gap_minutes))
            next_window = next_golden_slot(earliest, lang)
            nxt_clip = db.get(Clip, nxt.clip_id) if nxt and nxt.clip_id else None
            out_accounts.append({
                "id": acc.id, "platform": acc.platform, "handle": acc.handle, "language": lang,
                "topic": acc.topic, "autopilot": acc.autopilot, "status": acc.status,
                "today": done_today, "today_planned": len(today), "cap": cap, "daily_cap": acc.daily_cap,
                "campaigns": [{"id": c.id, "name": c.name, "source": c.source, "manual_pending": c.id in pending_manual}
                              for c in served],
                "works_for": works_for(acc), "paused": bool(acc.paused), "min_gap_minutes": acc.min_gap_minutes,
                "totals": totals.get(acc.id, {**_ZERO, "by_source": {}}),
                "ready_clips": avail,
                "next": None if nxt is None else {
                    "at": _aware(nxt.scheduled_at).isoformat() if nxt.scheduled_at else None,
                    "title": nxt.title, "clip_ready": bool(nxt_clip and nxt_clip.video_path),
                    "campaign": camp_by_id[nxt.campaign_id].name if nxt.campaign_id in camp_by_id else None},
                "next_window": next_window.isoformat() if state_ in ("ok", "starving") and nxt is None else None,
                "last_published_at": _aware(last.published_at).isoformat() if last and last.published_at else None,
                "last_url": last.url if last else None,
                "state": state_, "why": why,
            })
        # Cobertura por tema.
        topics = []
        for key, name in TOPICS.items():
            accs = [a for a in out_accounts if a["topic"] == key and a["autopilot"] and a["status"] == "active"]
            joined = [c for c in camps if c.joined and (c.topic or "general") == key]
            open_ = [c for c in camps if not c.joined and (c.topic or "general") == key]
            clips_ready = sum(1 for clip in ready if (sources.get(clip.source_id) and sources[clip.source_id].campaign_id
                              and (camp_by_id.get(sources[clip.source_id].campaign_id) is not None)
                              and (camp_by_id[sources[clip.source_id].campaign_id].topic or "general") == key))
            serving = [a for a in accs if a["campaigns"]]
            waiting = [a for a in accs if a["state"] == "waiting"]
            if joined and accs and not serving:
                note = "Sus campañas no pagan en las plataformas de estos canales"
            elif waiting and len(waiting) == len(accs):
                note = "Esperando que marques las tareas manuales de sus campañas"
            elif joined and not accs:
                note = "Tiene campañas pero ningún canal: sus clips van a los canales General"
            elif accs and not joined:
                note = f"Sin campañas unidas ({len(open_)} disponibles para unirte)" if open_ else "Sin campañas unidas"
            elif not accs and not joined:
                note = f"Sin cubrir ({len(open_)} campañas disponibles)" if open_ else "Sin cubrir"
            else:
                note = "Cubierto"
            topics.append({"topic": key, "name": name, "accounts": [a["handle"] for a in accs],
                           "joined": [c.name for c in joined], "available": len(open_),
                           "ready_clips": clips_ready, "covered": bool(serving) and not (waiting and len(waiting) == len(accs)),
                           "note": note})
    alerts = [f"{a['handle']}: {a['why']}" for a in out_accounts
              if a["state"] in ("stopped", "starving", "waiting") or (a["state"] == "off" and a["status"] != "active")]
    return {"accounts": out_accounts, "topics": topics, "alerts": alerts, "now": now.isoformat(),
            "control": control, "summary": _summary(state, control, out_accounts, camps)}


PER_ACCOUNT_READY = 2


def _source_on_disk(src: SourceVideo | None) -> bool:
    from pathlib import Path
    return bool(src and src.path and Path(src.path).exists())


def refill_starving(state: AppState, config: dict, now: datetime) -> list[int]:
    """Que cada cuenta tenga su clip hecho ANTES de su hora: si una cuenta activa no tiene clips listos
    de sus campañas, se editan ya (con prioridad) los mejores candidatos de esas campañas."""
    board = accounts_board(state, now)
    picked: list[int] = []
    with state.sessions.begin() as db:
        sources = {s.id: s for s in db.scalars(select(SourceVideo))}
        for a in board["accounts"]:
            if a["state"] != "starving" or a["ready_clips"] >= PER_ACCOUNT_READY:
                continue
            camp_ids = {c["id"] for c in a["campaigns"] if not c["manual_pending"]}
            if not camp_ids:
                continue
            need = PER_ACCOUNT_READY - a["ready_clips"]
            for c in db.scalars(select(Clip).where(Clip.status == "candidate", Clip.score >= config["min_score"])
                                .order_by(Clip.score.desc())):
                src = sources.get(c.source_id)
                if not src or src.campaign_id not in camp_ids or c.id in picked or not _source_on_disk(src):
                    continue
                c.status = "rendering"
                picked.append(c.id)
                need -= 1
                if need <= 0:
                    break
    for cid in picked:
        state.queue.enqueue("render", {"clip_id": cid}, resource="cpu", priority=20, max_attempts=3)
    return picked
