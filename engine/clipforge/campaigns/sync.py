"""Sincroniza campañas, briefs y rechazos; vigila cambios de brief; aprende de rechazos."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from ..audit import record
from ..state import AppState
from ..storage.models import BudgetSnapshot, Campaign, Rejection, utcnow
from .rules import BRIEF_SCHEMA, Rules, brief_hash, parse_brief, sanitize

log = logging.getLogger("clipforge.campaigns")

# ---------- lectura flexible de los datos de la plataforma ----------

KEYS = {
    "id": ["id", "campaign_id", "campaignId", "slug", "uuid"],
    "name": ["name", "title", "nombre", "campaign_name"],
    "status": ["status", "estado", "state"],
    "budget_total": ["budget_total", "total_budget", "budget", "presupuesto", "presupuesto_total"],
    "budget_spent": ["budget_spent", "spent", "gastado", "paid_out", "presupuesto_gastado", "used_budget"],
    "max_per_clip": ["max_per_clip", "max_payout_per_clip", "maximo_por_clip", "max_payout", "cap_per_clip"],
    "min_views": ["min_views", "minimum_views", "vistas_minimas", "min_views_to_pay"],
    "brief": ["brief", "brief_text", "rules", "requirements", "reglas", "description", "descripcion"],
    "deadline": ["deadline", "end_date", "ends_at", "fecha_fin", "end"],
    "url": ["url", "link", "page_url"],
    "platforms": ["platforms", "plataformas", "allowed_platforms", "networks"],
    "cpm": ["cpm", "rate", "rate_per_1000", "cpm_usd", "pago_por_mil", "payout_per_1000"],
    "language": ["language", "idioma", "lang"],
}
PLATFORM_ALIASES = {"youtube": "youtube", "yt": "youtube", "shorts": "youtube", "youtube shorts": "youtube",
                    "instagram": "instagram", "ig": "instagram", "reels": "instagram", "tiktok": "tiktok",
                    "tik tok": "tiktok", "x": "x", "twitter": "x"}


def pick(item: dict, field: str) -> Any:
    for key in KEYS[field]:
        if key in item and item[key] not in (None, ""):
            return item[key]
    return None


def number(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    m = re.search(r"-?\d[\d.,]*", str(value))
    if not m:
        return None
    raw = m.group(0)
    if raw.count(",") and raw.count("."):
        raw = raw.replace(",", "") if raw.rfind(".") > raw.rfind(",") else raw.replace(".", "").replace(",", ".")
    elif raw.count(".") and all(len(g) == 3 for g in raw.split(".")[1:]):
        raw = raw.replace(".", "")  # 1.500 = mil quinientos
    elif raw.count(","):
        raw = raw.replace(",", ".") if len(raw.split(",")[-1]) <= 2 else raw.replace(",", "")
    try:
        return float(raw)
    except ValueError:
        return None


def platform_name(value: Any) -> str | None:
    return PLATFORM_ALIASES.get(str(value).strip().lower())


def map_campaign(item: dict) -> dict | None:
    cid, name = pick(item, "id"), pick(item, "name")
    if cid is None or not name:
        return None
    platforms: list[str] = []
    raw_p = pick(item, "platforms") or []
    if isinstance(raw_p, str):
        raw_p = re.split(r"[,/|]", raw_p)
    for p in raw_p:
        p = p.get("name") if isinstance(p, dict) else p
        n = platform_name(p)
        if n and n not in platforms:
            platforms.append(n)
    cpm: dict[str, float] = {}
    raw_cpm = pick(item, "cpm")
    if isinstance(raw_cpm, dict):
        for k, v in raw_cpm.items():
            n, val = platform_name(k), number(v)
            if n and val is not None:
                cpm[n] = val
    elif raw_cpm is not None and number(raw_cpm) is not None:
        cpm = {p: number(raw_cpm) for p in (platforms or ["tiktok"])}
    for p in list(PLATFORM_ALIASES.values()):  # p. ej. "cpm_youtube": 0.5
        for key in (f"cpm_{p}", f"{p}_cpm"):
            if key in item and number(item[key]) is not None:
                cpm[p] = number(item[key])
                if p not in platforms:
                    platforms.append(p)
    status = str(pick(item, "status") or "active").lower()
    status = "active" if status in {"active", "activa", "abierta", "open", "live", "running"} else (
        "ended" if status in {"ended", "finalizada", "closed", "cerrada", "completed", "terminada"} else "paused")
    deadline = None
    dl = pick(item, "deadline")
    if dl:
        try:
            deadline = datetime.fromisoformat(str(dl).replace("Z", "+00:00"))
        except ValueError:
            deadline = None
    brief = pick(item, "brief")
    if isinstance(brief, list | dict):
        brief = "\n".join(f"- {b}" for b in brief) if isinstance(brief, list) else "\n".join(
            f"{k}: {v}" for k, v in brief.items())
    return {
        "external_id": str(cid), "name": str(name)[:200], "status": status, "platforms": platforms, "cpm": cpm,
        "budget_total": number(pick(item, "budget_total")), "budget_spent": number(pick(item, "budget_spent")),
        "max_per_clip": number(pick(item, "max_per_clip")),
        "min_views": int(number(pick(item, "min_views")) or 0) or None,
        "brief": str(brief or "")[:20000], "deadline": deadline, "url": pick(item, "url"),
        "language": (str(pick(item, "language"))[:2].lower() if pick(item, "language") else None),
    }


def extract_items(result: Any) -> list[dict]:
    if isinstance(result, list):
        return [r for r in result if isinstance(r, dict)]
    if isinstance(result, dict):
        for key in ("campaigns", "campañas", "items", "data", "results", "clips"):
            if isinstance(result.get(key), list):
                return [r for r in result[key] if isinstance(r, dict)]
    return []


def find_tool(tools: list[dict], include: str, exclude: str = r"$^") -> str | None:
    for t in tools:
        name = t.get("name", "")
        text = f"{name} {t.get('description', '')}".lower()
        if re.search(include, name.lower()) and not re.search(exclude, name.lower()):
            return name
    for t in tools:
        text = f"{t.get('name', '')} {t.get('description', '')}".lower()
        if re.search(include, text) and not re.search(exclude, text):
            return t.get("name")
    return None


# ---------- reglas del brief ----------

async def read_rules(brief: str, ai) -> Rules:
    rules = parse_brief(brief)
    if ai is not None and brief.strip() and await ai.available(ai.text_model):
        data = await ai.extract_brief(brief, BRIEF_SCHEMA)
        if data:
            rules = rules.merge(sanitize(Rules.from_dict(data)))
    return sanitize(rules)


def rules_diff(old: dict, new: dict) -> list[str]:
    out = []
    for key in sorted(set(old) | set(new)):
        if key == "learned":
            continue
        if old.get(key) != new.get(key):
            out.append(f"{key}: {old.get(key)!r} → {new.get(key)!r}")
    return out


async def upsert_campaign(state: AppState, source: str, data: dict, ai, notify=None) -> tuple[int, bool]:
    """Crea o actualiza una campaña. Devuelve (id, brief_cambió)."""
    brief = data.pop("brief", "") or ""
    new_hash = brief_hash(brief) if brief else None
    with state.sessions() as db:
        camp = db.scalar(select(Campaign).where(Campaign.source == source,
                                                Campaign.external_id == data["external_id"]))
        old_hash = camp.brief_hash if camp else None
        old_rules = dict(camp.rules or {}) if camp else {}
    changed = bool(old_hash and new_hash and old_hash != new_hash)
    rules = None
    if new_hash and new_hash != old_hash:
        rules = (await read_rules(brief, ai)).to_dict()
        if old_rules.get("learned"):
            rules["learned"] = old_rules["learned"]
    with state.sessions.begin() as db:
        camp = db.scalar(select(Campaign).where(Campaign.source == source,
                                                Campaign.external_id == data["external_id"]))
        if camp is None:
            camp = Campaign(source=source, **{k: v for k, v in data.items() if k != "raw"})
            db.add(camp)
        else:
            for k, v in data.items():
                if v is not None and k != "raw":
                    setattr(camp, k, v)
            camp.updated_at = utcnow()
        if rules is not None:
            camp.brief_text, camp.brief_hash, camp.rules = brief, new_hash, rules
        db.flush()
        if camp.budget_spent is not None:
            db.add(BudgetSnapshot(campaign_id=camp.id, spent=camp.budget_spent))
        if changed:
            diff = rules_diff(old_rules, rules or {})
            record(db, "worker", "campaign.brief_changed", campaign_id=camp.id, changes=diff[:20])
        cid = camp.id
    if changed and notify is not None:
        diff = rules_diff(old_rules, rules or {})
        await notify(f"La campaña «{data['name']}» cambió su brief. " + ("; ".join(diff[:5]) or "Revisa el texto."))
    return cid, changed


# ---------- aprender de rechazos ----------

LEARN = [
    (r"texto|caption|descripci|hashtag|#|menci|@", "text", "Revisar texto y hashtags obligatorios"),
    (r"durac|duration|corto|short|largo|long", "duration", "Subir la duración mínima 5 s"),
    (r"m[uú]sica|music|copyright|audio", "music", "Evitar música de fondo con derechos"),
    (r"calidad|quality|borros|blurry|pixel|resoluci", "quality", "Usar plantilla a pantalla completa"),
    (r"marca de agua|watermark|logo", "watermark", "Sin marcas de agua ni logos ajenos"),
    (r"reutiliz|reused|duplicad|duplicate|repetid", "duplicate", "No repetir momentos ya enviados"),
    (r"idioma|language|ingl|english|espa", "language", "Revisar el idioma de la cuenta"),
]


def classify_rejection(reason: str) -> tuple[str | None, str | None]:
    low = reason.lower()
    for pat, rule, lesson in LEARN:
        if re.search(pat, low):
            return rule, lesson
    return None, None


def learn_from_rejection(state: AppState, campaign_id: int | None, clip_id: int | None, reason: str) -> dict:
    rule, lesson = classify_rejection(reason)
    with state.sessions.begin() as db:
        db.add(Rejection(campaign_id=campaign_id, clip_id=clip_id, reason=reason[:2000], rule=rule))
        camp = db.get(Campaign, campaign_id) if campaign_id else None
        if camp is not None and rule:
            rules = dict(camp.rules or {})
            learned = list(rules.get("learned", []))
            if lesson not in learned:
                learned.append(lesson)
            rules["learned"] = learned
            if rule == "duration":
                rules["min_duration"] = (rules.get("min_duration") or 15) + 5
            if rule == "quality" and not rules.get("template"):
                rules["template"] = "fill"
            camp.rules = rules
        record(db, "worker", "campaign.rejection", campaign_id=campaign_id, clip_id=clip_id, rule=rule)
    return {"rule": rule, "lesson": lesson}


async def sync_clipeamos(state: AppState, mcp, ai, notify=None) -> dict:
    tools = await mcp.list_tools()
    camp_tool = find_tool(tools, r"campa", r"clip|earn|ganan|shield|brief|detail")
    if camp_tool is None:
        raise RuntimeError("El MCP de Clipeamos no tiene herramienta de campañas")
    detail_tool = find_tool(tools, r"brief|detail|detalle")
    items = extract_items(await mcp.call(camp_tool, {}))
    seen, changed = 0, 0
    for item in items:
        data = map_campaign(item)
        if data is None:
            continue
        if not data["brief"] and detail_tool:
            try:
                detail = await mcp.call(detail_tool, {"campaign_id": data["external_id"], "id": data["external_id"]})
                extra = map_campaign({**item, **detail}) if isinstance(detail, dict) else None
                data["brief"] = (extra or {}).get("brief") or (detail if isinstance(detail, str) else "")
            except Exception as exc:  # noqa: BLE001
                log.warning("No se pudo leer el brief de %s: %s", data["name"], exc)
        _, ch = await upsert_campaign(state, "clipeamos", data, ai, notify)
        seen += 1
        changed += ch
    with state.sessions.begin() as db:
        record(db, "worker", "campaigns.synced", source="clipeamos", campaigns=seen, briefs_changed=changed,
               tools=[t.get("name") for t in tools][:30])
    return {"campaigns": seen, "briefs_changed": changed, "at": datetime.now(UTC).isoformat()}
