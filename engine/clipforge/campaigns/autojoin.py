"""ClipForge se une sola a campañas de Content Rewards que encajan (decisión de limo, 15-dic-2026:
"únicamente trabajamos con las reglas que nos dan"). Solo hay que avisarle ANTES de arrancar si una
campaña pide algo que ClipForge no puede hacer sola (bio, Discord, formulario...): eso lo hace el
freno de tareas manuales ("Ya las hice") + el aviso de notify_manual.

Qué se une:
- de clipping (las de UGC/slideshow ya están "excluded"), activa y sin unir;
- paga en una red donde hay cuentas que ya publican (hoy YouTube);
- su tema tiene canal propio (o va a General) y ese tema no tiene ya MAX_PER_TOPIC campañas;
- le queda presupuesto (≥ MIN_BUDGET_LEFT y ≥ 15 %);
- sus reglas públicas no la hacen imposible (cuentas dedicadas a la marca, pedir acceso, sonido oficial,
  carrusel, público de un país que no tenemos).
Máximo MAX_PER_RUN uniones por pasada; cada una se anota en la auditoría y se avisa a limo.
"""

from __future__ import annotations

import logging
import re

from sqlalchemy import select

from ..audit import record
from ..control import account_block, assigned_topics, load_control, source_allowed
from ..state import AppState
from ..storage.models import Account, Campaign
from .manual import MATERIAL_TASK, manual_rules
from .topics import TOPICS, account_accepts

log = logging.getLogger(__name__)

# Campañas en otro idioma (nuestros canales son en inglés) que no traen el campo de idioma.
FOREIGN = re.compile(r"\b(hablando|visitas|por cada|español|espanol|français|francais|kliping|kampanja|"
                     r"clipe|cortes|deutsch|italiano|português|portugues)\b|[\u0600-\u06FF\u0400-\u04FF]", re.I)

MAX_PER_TOPIC = 2
MAX_PER_RUN = 2
MIN_BUDGET_LEFT = 300.0
# Tareas que hacen la campaña imposible para nuestras cuentas: no se une.
BLOCKERS = ("dedicadas", "Solicitar acceso", "sonido oficial", "carrusel", "público del país")


def _left(c: Campaign) -> float | None:
    if c.budget_total is None:
        return None
    return max(0.0, (c.budget_total or 0) - (c.budget_spent or 0))


SOURCE = "contentrewards"


def _workers(db, state: AppState, control: dict) -> list[Account]:
    """Cuentas que ahora mismo pueden publicar campañas de Content Rewards."""
    from ..autopilot import publisher_ready
    return [a for a in db.scalars(select(Account).where(Account.status == "active", Account.autopilot.is_(True)))
            if publisher_ready(state, a.platform) and account_block(control, a) is None
            and source_allowed(control, a, SOURCE)]


def candidates(state: AppState) -> list[dict]:
    control = load_control(state)
    with state.sessions() as db:
        accs = _workers(db, state, control)
        assigned = assigned_topics(control, accs, SOURCE)
        camps = db.scalars(select(Campaign).where(Campaign.source == "contentrewards",
                                                  Campaign.status == "active")).all()
        langs = {a.language or "es" for a in accs}
        per_topic: dict[str, int] = {}
        for c in camps:
            if c.joined:
                key = (c.topic or "general") if (c.topic or "general") in assigned else "general"
                per_topic[key] = per_topic.get(key, 0) + 1
        out = []
        for c in camps:
            if c.joined or not c.url:
                continue
            topic = c.topic or "general"
            bucket = topic if topic in assigned else "general"
            reasons = []
            serving = [a for a in accs if account_accepts(a.topic, topic, assigned)
                       and (c.cpm or {}).get(a.platform, 0) > 0]
            if not serving:
                reasons.append("no paga en una red donde publiquemos o su tema no tiene canal")
            if per_topic.get(bucket, 0) >= MAX_PER_TOPIC:
                reasons.append(f"el tema ya tiene {MAX_PER_TOPIC} campañas")
            left = _left(c)
            if left is not None and (left < MIN_BUDGET_LEFT or (c.budget_total and left / c.budget_total < 0.15)):
                reasons.append("casi sin presupuesto")
            if c.language and c.language not in langs:
                reasons.append(f"idioma {c.language}")
            elif "en" in langs and len(langs) == 1 and FOREIGN.search(c.name or ""):
                reasons.append("parece en otro idioma")
            tasks = [t for t in manual_rules(c.rules, c.brief_text or "") if t != MATERIAL_TASK]
            blockers = [t for t in tasks if any(b in t for b in BLOCKERS)]
            if blockers:
                reasons.append("pide algo que no podemos: " + blockers[0])
            best = max(((c.cpm or {}).get(a.platform, 0) for a in serving), default=0)
            out.append({"id": c.id, "name": c.name, "url": c.url, "topic": topic, "bucket": bucket,
                        "cpm": best, "left": left, "tasks": tasks, "ok": not reasons, "why_not": reasons,
                        "accounts": [a.handle for a in serving]})
    # Mejor primero: más pago por vista y más presupuesto por delante.
    out.sort(key=lambda d: (not d["ok"], -d["cpm"], -(d["left"] or 0)))
    return out


async def run(state: AppState, notify=None, joiner=None) -> dict:
    from .cr_submitter import CRAuthError, CRCaptchaError, CRError, join_campaign
    joiner = joiner or join_campaign
    picked, taken = [], {}
    for d in candidates(state):
        if not d["ok"] or len(picked) >= MAX_PER_RUN:
            continue
        if taken.get(d["bucket"], 0) + _joined_in(state, d["bucket"]) >= MAX_PER_TOPIC:
            continue
        try:
            res = await joiner(state.settings.data_dir, d["url"])
        except (CRAuthError, CRCaptchaError):
            raise
        except CRError as exc:
            log.warning("No se pudo unir a %s: %s", d["name"], exc)
            continue
        if not res.get("joined"):
            continue
        with state.sessions.begin() as db:
            db.get(Campaign, d["id"]).joined = True
            record(db, "worker", "cr.joined_auto", campaign_id=d["id"], cpm=d["cpm"], topic=d["topic"])
        taken[d["bucket"]] = taken.get(d["bucket"], 0) + 1
        picked.append(d)
        if notify is not None:
            name = TOPICS.get(d["topic"], d["topic"])
            extra = (" Antes de arrancar tendrás que: " + "; ".join(d["tasks"])) if d["tasks"] else ""
            await notify(f"ClipForge se unió a «{d['name']}» ({name}, ${d['cpm']:g} por 1K vistas)."
                         f" La publican: {', '.join(d['accounts'][:4])}.{extra}")
    return {"joined": [d["name"] for d in picked]}


def _joined_in(state: AppState, bucket: str) -> int:
    control = load_control(state)
    with state.sessions() as db:
        assigned = assigned_topics(control, _workers(db, state, control), SOURCE)
        n = 0
        for c in db.scalars(select(Campaign).where(Campaign.source == "contentrewards", Campaign.joined.is_(True),
                                                   Campaign.status == "active")):
            t = c.topic or "general"
            n += (t if t in assigned else "general") == bucket
        return n
