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
    "name": ["name", "title", "nombre", "titulo", "campaign_name"],
    "status": ["status", "estado", "state", "acceso"],
    "budget_total": ["budget_total", "total_budget", "budget", "presupuesto", "presupuesto_total"],
    "budget_spent": ["budget_spent", "spent", "gastado", "paid_out", "presupuesto_gastado", "used_budget"],
    "max_per_clip": ["max_per_clip", "max_payout_per_clip", "maximo_por_clip", "max_payout", "cap_per_clip"],
    "min_views": ["min_views", "minimum_views", "vistas_minimas", "min_views_to_pay", "min_visitas_por_clip"],
    "brief": ["brief", "brief_text", "rules", "requirements", "reglas", "description", "descripcion"],
    "deadline": ["deadline", "end_date", "ends_at", "fecha_fin", "end"],
    "url": ["url", "link", "page_url", "enlace"],
    "platforms": ["platforms", "plataformas", "allowed_platforms", "networks", "redes"],
    "cpm": ["cpm", "rate", "rate_per_1000", "cpm_usd", "pago_por_mil", "payout_per_1000"],
    "language": ["language", "idioma", "lang"],
    "category": ["category", "categoria", "categoría", "tema", "topic"],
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


def unwrap(value: Any) -> Any:
    """Clipeamos envuelve el texto de terceros: {"contenido_no_fiable": "...", "recortado": false}."""
    if isinstance(value, dict):
        if "contenido_no_fiable" in value and len(value) <= 3:
            return value["contenido_no_fiable"]
        return {k: unwrap(v) for k, v in value.items()}
    if isinstance(value, list):
        return [unwrap(v) for v in value]
    return value


def _cents(value: Any) -> float | None:
    n = number(value)
    return None if n is None else round(n / 100, 4)


def map_campaign(item: dict) -> dict | None:
    item = unwrap(item)
    # Formato Clipeamos: importes en céntimos y reglas anidadas.
    if isinstance(item.get("reglas"), dict):
        for k, v in item["reglas"].items():
            item.setdefault(k, v)
    if isinstance(item.get("cpm_por_red_cents"), dict):
        item.setdefault("cpm", {k: _cents(v) for k, v in item["cpm_por_red_cents"].items()})
    elif item.get("cpm_cents") is not None:
        item.setdefault("cpm", _cents(item["cpm_cents"]))
    if item.get("presupuesto_original_cents") is not None:
        total = _cents(item["presupuesto_original_cents"])
        item.setdefault("budget_total", total)
        if item.get("presupuesto_disponible_cents") is not None and total is not None:
            item.setdefault("budget_spent", round(total - _cents(item["presupuesto_disponible_cents"]), 2))
    if item.get("puede_subir") is False or item.get("fuera_de_presupuesto") is True:
        item["status"] = "paused"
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
    status = "active" if status in {"active", "activa", "abierta", "abiertas", "open", "live", "running"} else (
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
        "category": str(pick(item, "category") or "")[:40] or None,
    }


def extract_items(result: Any) -> list[dict]:
    if isinstance(result, list):
        return [r for r in result if isinstance(r, dict)]
    if isinstance(result, dict):
        for key in ("campaigns", "campañas", "campanas", "items", "data", "results", "clips"):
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

_INSTRUCTION = re.compile(r"\b(must|required?|includ\w*|add|put|obligatori\w*|debes?|incluy\w*|pon(er|ga)?|agreg\w*|añad\w*)\b", re.I)


def _is_instructed(phrase: str, brief: str) -> bool:
    """La IA solo puede proponer un texto obligatorio si el brief lo pide de verdad: la frase va
    justo después (≤80 caracteres) de una instrucción ("must include…", "debes poner…"). Las comillas
    solas no bastan (las descripciones copiadas suelen ir entre comillas) y un rótulo como
    "Texto obligatorio en la descripción" no es el texto en sí."""
    low, p = brief.lower(), phrase.lower().strip()
    if not p or _INSTRUCTION.search(p) or len(p) > 120:
        return False
    for m in re.finditer(re.escape(p), low):
        if _INSTRUCTION.search(brief[max(0, m.start() - 80):m.start()]):
            return True
    return False


async def read_rules(brief: str, ai) -> Rules:
    rules = parse_brief(brief)
    if ai is not None and brief.strip() and await ai.available(ai.text_model):
        data = await ai.extract_brief(brief, BRIEF_SCHEMA)
        if data:
            proposed = sanitize(Rules.from_dict(data))
            proposed.required_text = [t for t in proposed.required_text if _is_instructed(t, brief)]
            proposed.title_must_include = [t for t in proposed.title_must_include if _is_instructed(t, brief)]
            rules = rules.merge(proposed)
    return sanitize(rules)


def rules_diff(old: dict, new: dict) -> list[str]:
    out = []
    for key in sorted(set(old) | set(new)):
        if key in ("learned", "manual_ack", "full_brief", "manual_notified"):
            continue
        if old.get(key) != new.get(key):
            out.append(f"{key}: {old.get(key)!r} → {new.get(key)!r}")
    return out


async def upsert_campaign(state: AppState, source: str, data: dict, ai, notify=None,
                          force_rules: bool = False) -> tuple[int, bool]:
    """Crea o actualiza una campaña. Devuelve (id, brief_cambió)."""
    brief = data.pop("brief", "") or ""
    category = data.pop("category", None)
    new_hash = brief_hash(brief) if brief else None
    with state.sessions() as db:
        camp = db.scalar(select(Campaign).where(Campaign.source == source,
                                                Campaign.external_id == data["external_id"]))
        old_hash = camp.brief_hash if camp else None
        old_rules = dict(camp.rules or {}) if camp else {}
    changed = bool(old_hash and new_hash and old_hash != new_hash)
    rules = None
    if new_hash and (new_hash != old_hash or force_rules):
        rules = (await read_rules(brief, ai)).to_dict()
        for keep in ("learned", "manual_ack", "full_brief", "manual_notified"):  # el check sigue valiendo si las tareas no cambian (hash)
            if old_rules.get(keep):
                rules[keep] = old_rules[keep]
    elif brief and "source_channels" not in old_rules and old_hash:
        # Campañas guardadas antes de existir las fuentes autorizadas: se completan sin IA.
        quick = parse_brief(brief)
        rules = {**old_rules, "source_channels": quick.source_channels,
                 "source_from": quick.source_from, "source_to": quick.source_to}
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
        if category:
            camp.raw = {**(camp.raw or {}), "category": category}
        if (camp.topic is None or rules is not None or category) and not (camp.raw or {}).get("topic_manual"):
            from .topics import campaign_topic
            camp.topic = campaign_topic(camp.name, (camp.raw or {}).get("category"), camp.brief_text or brief)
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


VOLATILE = re.compile(r"presupuesto|gastado|mis_|mi_|ganad|enviad|aprobad|cifras|estadistic|enlace|cpm|acceso|"
                      r"puede_subir|fuera_de|destacada|nueva|_pct|actualizad|updated|stats")


def _stable_brief(detail: Any) -> Any:
    """Quita lo que cambia solo (presupuesto, mis cifras...) para que el vigilante de brief no salte en falso."""
    if isinstance(detail, dict):
        return {k: _stable_brief(v) for k, v in detail.items() if not VOLATILE.search(str(k).lower())}
    if isinstance(detail, list):
        return [_stable_brief(v) for v in detail]
    return detail


async def sync_clipeamos(state: AppState, mcp, ai, notify=None) -> dict:
    import json as _json
    tools = await mcp.list_tools()
    camp_tool = find_tool(tools, r"campa", r"clip|earn|ganan|shield|brief|detail")
    if camp_tool is None:
        raise RuntimeError("El MCP de Clipeamos no tiene herramienta de campañas")
    detail_tool = find_tool(tools, r"brief|detail|detalle", r"clip")
    props = next((t.get("inputSchema", {}).get("properties", {}) for t in tools if t.get("name") == camp_tool), {})
    dprops = next((t.get("inputSchema", {}).get("properties", {}) for t in tools if t.get("name") == detail_tool), {})
    items: list[dict] = []
    for page in range(1, 11):  # máximo 10 páginas
        args = {"pagina": page} if "pagina" in props else ({"page": page} if "page" in props else {})
        res = await mcp.call(camp_tool, args)
        items += extract_items(res)
        if not args or not (isinstance(res, dict) and res.get("hay_mas", res.get("has_more"))):
            break
    seen, changed = 0, 0
    for item in items:
        data = map_campaign(item)
        if data is None:
            continue
        if detail_tool:
            key = "campaign_id" if "campaign_id" in dprops or not dprops else next(iter(dprops))
            cid = int(data["external_id"]) if data["external_id"].isdigit() else data["external_id"]
            try:
                detail = unwrap(await mcp.call(detail_tool, {key: cid}))
                if isinstance(detail, dict):
                    extra = map_campaign({**item, **detail}) or {}
                    brief = extra.get("brief") or ""
                    # La ficha completa (textos obligatorios, hashtags, reglas) también es brief.
                    stable = _stable_brief(detail)
                    full = _json.dumps(stable, ensure_ascii=False)[:18000]
                    data["brief"] = (brief + "\n\n" + full).strip()[:20000]
                elif isinstance(detail, str):
                    data["brief"] = detail[:20000]
            except Exception as exc:  # noqa: BLE001
                log.warning("No se pudo leer el brief de %s: %s", data["name"], exc)
        _, ch = await upsert_campaign(state, "clipeamos", data, ai, notify)
        seen += 1
        changed += ch
    with state.sessions.begin() as db:
        record(db, "worker", "campaigns.synced", source="clipeamos", campaigns=seen, briefs_changed=changed,
               tools=[t.get("name") for t in tools][:30])
    return {"campaigns": seen, "briefs_changed": changed, "at": datetime.now(UTC).isoformat()}


async def sync_contentrewards(state: AppState, ai, notify=None, fetch=None) -> dict:
    """Campañas públicas de Content Rewards (sin API: lee su directorio público)."""
    from .contentrewards import fetch_campaigns
    items = await (fetch or fetch_campaigns)()
    seen, changed = 0, 0
    from .contentrewards import classify
    excluded = {str(i["id"]): i["excluded"] for i in items if i.get("excluded")}
    listed = {str(i["id"]) for i in items}
    with state.sessions.begin() as db:
        for c in db.scalars(select(Campaign).where(Campaign.source == "contentrewards")):
            if c.external_id not in listed:
                if classify(c.name, c.brief_text or "") != "clipping":
                    excluded[c.external_id] = "ugc"
                elif len(listed) >= 20 and c.status == "active" and not c.joined:
                    c.status = "ended"  # ya no aparece en el directorio público
                    continue
            if c.external_id in excluded and c.status != "excluded":
                c.status = "excluded"
                record(db, "worker", "campaign.excluded", campaign_id=c.id, category=excluded[c.external_id])
            elif c.external_id in listed and c.external_id not in excluded and c.status == "excluded":
                c.status = "active"  # vuelve si ya no se considera UGC
    with state.sessions() as db:
        full = {c.external_id for c in db.scalars(select(Campaign).where(Campaign.source == "contentrewards"))
                if (c.rules or {}).get("full_brief")}
    for item in items:
        if item.get("excluded"):
            continue
        data = map_campaign(item)
        if data is None:
            continue
        if data["external_id"] in full:
            data["brief"] = ""  # ya tenemos el brief completo leído con tu sesión: no se pisa
        _, ch = await upsert_campaign(state, "contentrewards", data, ai, notify)
        seen += 1
        changed += ch
    with state.sessions.begin() as db:
        record(db, "worker", "campaigns.synced", source="contentrewards", campaigns=seen, briefs_changed=changed)
    return {"campaigns": seen, "briefs_changed": changed, "at": datetime.now(UTC).isoformat()}


async def read_full_briefs(state: AppState, ai, notify=None, reader=None, doc_reader=None) -> dict:
    """Brief completo y recursos (con tu sesión, solo lectura) de las campañas de CR a las que estás unido."""
    from .cr_submitter import read_campaign
    from .material import google_doc
    reader = reader or read_campaign
    doc_reader = doc_reader or google_doc
    with state.sessions() as db:
        camps = [(c.id, c.external_id, c.name, c.url, c.brief_text or "") for c in db.scalars(
            select(Campaign).where(Campaign.source == "contentrewards", Campaign.joined.is_(True),
                                   Campaign.status == "active"))]
    done = 0
    for cid, ext, name, url, old in camps:
        from .cr_submitter import CRAuthError, CRError
        try:
            page = await reader(state.settings.data_dir, url or f"https://contentrewards.com/c/campaigns/{ext}")
        except CRAuthError:
            raise
        except CRError:
            continue
        text = (page.get("text") or "").strip()
        if not text:
            continue
        i = text.find(name)
        if 0 < i < 300:  # quita la cabecera de la web (botones y TU usuario), que no es parte del brief
            text = text[i:]
        from . import material
        for did in material.doc_ids("\n".join(page.get("links") or []) + "\n" + text):
            try:
                doc = await doc_reader(did)
            except Exception:  # noqa: BLE001 - un documento privado o caído no impide el resto
                continue
            if doc.get("text"):
                text += "\n\nDocumento de la campaña:\n" + str(doc["text"])
                page["links"] = list(dict.fromkeys(list(page.get("links") or []) + list(doc.get("links") or [])))
        from .contentrewards import classify
        if classify(name, text) != "clipping":
            # El brief completo revela que no es clipping (contenido propio/promoción): fuera, como acordado.
            with state.sessions.begin() as db:
                db.get(Campaign, cid).status = "excluded"
                record(db, "worker", "campaign.excluded_full_brief", campaign_id=cid)
            if notify is not None:
                await notify(f"«{name}» no es de clipping (pide crear contenido propio): ClipForge no la trabajará.")
            continue
        links = "\n".join(page.get("links") or [])
        brief = f"{text}\n\nEnlaces:\n{links}" if links else text
        await upsert_campaign(state, "contentrewards", {"external_id": ext, "name": name, "brief": brief}, ai, notify)
        with state.sessions.begin() as db:
            c = db.get(Campaign, cid)
            c.rules = {**(c.rules or {}), "full_brief": True}
            record(db, "worker", "campaign.full_brief", campaign_id=cid, links=len(page.get("links") or []))
        await notify_manual(state, cid, notify)
        done += 1
    return {"read": done}


async def notify_manual(state: AppState, cid: int, notify=None) -> list[str]:
    """Avisa a limo UNA vez (por lista de tareas) de lo que tiene que hacer antes de que la campaña arranque."""
    from ..storage.models import SourceVideo
    from .manual import manual_hash, manual_pending
    with state.sessions.begin() as db:
        c = db.get(Campaign, cid)
        has_mat = bool(db.scalar(select(SourceVideo.id).where(SourceVideo.campaign_id == cid,
                                                              SourceVideo.status != "failed").limit(1)))
        tasks = manual_pending(c.rules, c.brief_text or "", has_material=has_mat)
        h = manual_hash(tasks) if tasks else None
        if not tasks or (c.rules or {}).get("manual_notified") == h:
            return []
        c.rules = {**(c.rules or {}), "manual_notified": h}
        name = c.name
    if notify is not None:
        await notify(f"Antes de que «{name}» arranque tienes que: " + "; ".join(t.rstrip(".") for t in tasks)
                     + ". Luego marca \"Ya las hice\" en la campaña.")
    return tasks


def _norm(t: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w$ ]+", " ", t.lower())).strip()


async def detect_joined(state: AppState, page_text=None, reader=None) -> list[str]:
    """Marca como unidas las campañas de CR que salen en 'Mis campañas' y cuya página dice "Se unió".
    Si una campaña unida no está en el radar (CR no la lista), la crea leyendo su página.
    Nunca desmarca: salir de una campaña lo decide limo."""
    from .contentrewards import CAMPAIGN_URL, classify
    from .cr_submitter import CRAuthError, CRError, my_campaigns_text, page_platforms, read_campaign
    page_text = page_text or my_campaigns_text
    reader = reader or read_campaign
    got = await page_text(state.settings.data_dir)
    raw, ids = (got.get("text", ""), set(got.get("ids") or [])) if isinstance(got, dict) else (got, set())
    text = _norm(raw)
    with state.sessions() as db:
        known = {c.external_id for c in db.scalars(select(Campaign).where(Campaign.source == "contentrewards"))}
        cands = [(c.id, c.external_id, c.name, c.url) for c in db.scalars(
            select(Campaign).where(Campaign.source == "contentrewards", Campaign.joined.is_(False),
                                   Campaign.status == "active"))
            if c.external_id in ids or (_norm(c.name) and _norm(c.name) in text)]
    joined = []
    for cid, ext, name, url in cands[:15]:
        try:
            page = await reader(state.settings.data_dir, url or CAMPAIGN_URL.format(id=ext))
        except CRAuthError:
            raise
        except CRError:
            continue
        if page.get("joined"):
            with state.sessions.begin() as db:
                db.get(Campaign, cid).joined = True
                record(db, "worker", "cr.joined_detected", campaign_id=cid)
            joined.append(name)
    for ext in sorted(ids - known)[:10]:
        url = CAMPAIGN_URL.format(id=ext)
        try:
            page = await reader(state.settings.data_dir, url)
        except CRAuthError:
            raise
        except CRError:
            continue
        title = (page.get("title") or "").strip()
        if not page.get("joined") or not title:
            continue
        kind = classify(title, page.get("text", ""))
        cpm = page_platforms(page.get("text", ""))
        with state.sessions.begin() as db:
            camp = Campaign(source="contentrewards", external_id=ext, name=title[:200], url=url,
                            status="active" if kind == "clipping" else "excluded", joined=True,
                            platforms=list(cpm), cpm=cpm)
            db.add(camp)
            db.flush()
            record(db, "worker", "cr.joined_detected", campaign_id=camp.id, new=True, kind=kind)
        if kind == "clipping":
            joined.append(title)
    return joined
