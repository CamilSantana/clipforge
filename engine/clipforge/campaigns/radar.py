"""Radar de campañas: cuánto deja de verdad cada campaña por clip, con lo que sabemos de ti.

Ganancia esperada por clip en una plataforma =
    E[ min(máx. por clip, CPM · vistas / 1000) · 1(vistas ≥ mínimo) ]
con vistas ~ log-normal centrada en tu mediana real de esa plataforma (o 1.100 si aún
no hay datos, lo que hacían tus clips de Kesto). Después se ajusta por la carrera de
presupuesto: si el dinero de la campaña se acaba antes de que el clip junte vistas,
vale menos.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from statistics import NormalDist

PRIOR_MEDIAN_VIEWS = 1100
SIGMA = 1.1  # dispersión típica de vistas en clips cortos (log)
_Q = [NormalDist().inv_cdf((i + 0.5) / 200) for i in range(200)]


@dataclass
class BudgetRace:
    remaining: float | None
    burn_per_hour: float | None
    hours_left: float | None
    factor: float


def expected_per_clip(cpm: float, median_views: float, min_views: int | None,
                      max_per_clip: float | None) -> tuple[float, float]:
    """Devuelve (ganancia esperada USD, probabilidad de llegar al mínimo)."""
    if cpm <= 0:
        return 0.0, 0.0
    mu = math.log(max(median_views, 1))
    total, hit = 0.0, 0
    for z in _Q:
        views = math.exp(mu + SIGMA * z)
        if min_views and views < min_views:
            continue
        hit += 1
        pay = cpm * views / 1000
        total += min(pay, max_per_clip) if max_per_clip else pay
    return total / len(_Q), hit / len(_Q)


def budget_race(total: float | None, spent: float | None, snapshots: list[tuple[datetime, float]],
                deadline: datetime | None, now: datetime | None = None) -> BudgetRace:
    now = now or datetime.now(UTC)
    remaining = (total - (spent or 0)) if total else None
    burn = None
    recent = sorted((t if t.tzinfo else t.replace(tzinfo=UTC), s) for t, s in snapshots
                    if (t if t.tzinfo else t.replace(tzinfo=UTC)) >= now - timedelta(hours=48))
    if len(recent) >= 2 and recent[-1][0] > recent[0][0]:
        hours = (recent[-1][0] - recent[0][0]).total_seconds() / 3600
        burn = max(0.0, (recent[-1][1] - recent[0][1]) / hours) if hours >= 0.5 else None
    hours_left = None
    if remaining is not None and burn:
        hours_left = remaining / burn
    if deadline:
        dl = deadline if deadline.tzinfo else deadline.replace(tzinfo=UTC)
        until = (dl - now).total_seconds() / 3600
        hours_left = until if hours_left is None else min(hours_left, until)
    if remaining is not None and remaining <= 0:
        factor = 0.0
    elif hours_left is None:
        factor = 1.0
    else:
        # Un clip junta la mayoría de sus vistas en 48–72 h.
        factor = max(0.0, min(1.0, hours_left / 60))
    return BudgetRace(remaining, burn, hours_left, round(factor, 3))


def rank_campaign(c: dict, medians: dict[str, float], my_platforms: set[str],
                  snapshots: list[tuple[datetime, float]], now: datetime | None = None) -> dict:
    rules = c.get("rules") or {}
    platforms = c.get("platforms") or rules.get("platforms") or list((c.get("cpm") or {}).keys())
    min_views = rules.get("min_views") or c.get("min_views")
    per_platform = {}
    for p in platforms:
        cpm = float((c.get("cpm") or {}).get(p) or 0)
        e, prob = expected_per_clip(cpm, medians.get(p, PRIOR_MEDIAN_VIEWS), min_views, c.get("max_per_clip"))
        per_platform[p] = {"cpm": cpm, "expected": round(e, 3), "p_min_views": round(prob, 3),
                           "have_account": p in my_platforms}
    race = budget_race(c.get("budget_total"), c.get("budget_spent"), snapshots, c.get("deadline"), now)
    usable = [v["expected"] for p, v in per_platform.items() if p in my_platforms]
    best_any = max((v["expected"] for v in per_platform.values()), default=0.0)
    best = max(usable, default=0.0)
    blockers = []
    if not usable:
        blockers.append("No tienes cuenta en las plataformas que paga")
    if race.factor == 0:
        blockers.append("Presupuesto agotado o campaña terminada")
    if c.get("status") != "active":
        blockers.append("Campaña no activa")
    return {
        "score": round(best * race.factor * (1.0 if c.get("status") == "active" else 0.0), 4),
        "expected_per_clip": round(best, 3),
        "potential_per_clip": round(best_any, 3),
        "platforms": per_platform,
        "budget": {"remaining": race.remaining, "burn_per_hour": race.burn_per_hour,
                   "hours_left": None if race.hours_left is None else round(race.hours_left, 1),
                   "factor": race.factor},
        "blockers": blockers,
    }


def recent_snapshots(db, now: datetime | None = None) -> dict[int, list[tuple[datetime, float]]]:
    """Gasto de las últimas 48 h de todas las campañas, en una sola consulta (la carrera de presupuesto no
    mira más atrás; leer todo el historial campaña por campaña era lo que más cargaba el dashboard)."""
    from sqlalchemy import select

    from ..storage.models import BudgetSnapshot
    since = (now or datetime.now(UTC)) - timedelta(hours=48)
    out: dict[int, list[tuple[datetime, float]]] = {}
    for cid, at, spent in db.execute(select(BudgetSnapshot.campaign_id, BudgetSnapshot.at, BudgetSnapshot.spent)
                                     .where(BudgetSnapshot.at >= since).order_by(BudgetSnapshot.at)).all():
        out.setdefault(cid, []).append((at, spent))
    return out


def median_views(db) -> dict[str, float]:
    """Mediana real de vistas por plataforma (con al menos 3 clips publicados)."""
    import statistics

    from sqlalchemy import select

    from ..storage.models import Account, Publication
    out: dict[str, list[int]] = {}
    rows = db.execute(select(Account.platform, Publication.views).join(Account, Publication.account_id == Account.id)
                      .where(Publication.views.is_not(None), Publication.status == "published")).all()
    for platform, views in rows:
        out.setdefault(platform, []).append(views)
    return {p: float(statistics.median(v)) for p, v in out.items() if len(v) >= 3}
