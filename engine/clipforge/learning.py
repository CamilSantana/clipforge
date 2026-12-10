"""Fase 5: métricas, aprendizaje, ganancias estimadas e informes.

- Métricas a 1 h, 24 h, 72 h y 7 días con la API oficial de YouTube (vistas, likes,
  comentarios) y YouTube Analytics (retención media) cuando ya hay datos.
- A las 72 h cada clip cuenta como victoria o derrota frente a la mediana de su cuenta:
  eso alimenta el ADN de estilo (Thompson sampling) y un modelo logístico pequeño que
  reajusta los pesos de la fórmula viral cuando hay suficientes ejemplos.
- Ganancia estimada por publicación con las reglas de su campaña.
- Termómetro de la IA: cuánto acierta el puntaje con las vistas reales.
"""

from __future__ import annotations

import json
import math
import statistics
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from sqlalchemy import select

from .audit import record
from .campaigns.radar import PRIOR_MEDIAN_VIEWS
from .jobs.worker import PermanentError
from .publishers import youtube
from .state import AppState
from .storage.models import (Account, Campaign, Clip, Publication, PublicationMetric, StyleGene,
                             utcnow)
from .storage.secrets_repo import get_secret, put_secret

CHECKPOINTS = (1, 24, 72, 168)
LEARN_AT = 72
FEATURES = ("gancho", "texto", "audio", "visual", "ia")
MIN_SAMPLES = 30


def schedule_metrics(state: AppState, pub_id: int) -> None:
    for h in CHECKPOINTS:
        state.queue.enqueue("metrics", {"publication_id": pub_id, "hours": h}, resource="net",
                            delay=timedelta(hours=h), max_attempts=4, priority=150)


def estimate_earnings(views: int, platform: str, camp: Campaign | None) -> float | None:
    if camp is None:
        return None
    rules = camp.rules or {}
    min_views = rules.get("min_views") or camp.min_views
    if min_views and views < min_views:
        return 0.0
    pay = float((camp.cpm or {}).get(platform, 0)) * views / 1000
    if camp.max_per_clip:
        pay = min(pay, camp.max_per_clip)
    return round(pay, 2)


# ---------- modelo logístico (pesos de la fórmula) ----------

def load_model(state: AppState) -> dict:
    with state.sessions() as db:
        raw = get_secret(db, state.vault, "app:learning", "model")
    return json.loads(raw) if raw else {"w": [0.0] * len(FEATURES), "b": 0.0, "n": 0}


def features_of(clip: Clip) -> list[float]:
    d = clip.score_detail or {}
    return [float(d.get(f, 0) or 0) / (10 if f == "ia" else 1) for f in FEATURES]


def update_model(model: dict, x: list[float], y: int, lr: float = 0.05) -> dict:
    z = model["b"] + sum(w * xi for w, xi in zip(model["w"], x))
    p = 1 / (1 + math.exp(-max(-30, min(30, z))))
    g = p - y
    model["w"] = [w - lr * (g * xi + 0.01 * w) for w, xi in zip(model["w"], x)]
    model["b"] -= lr * g
    model["n"] += 1
    return model


def learned_weights(state: AppState) -> dict[str, float] | None:
    """Pesos aprendidos para la fórmula si ya hay ejemplos suficientes (si no, None)."""
    m = load_model(state)
    if m["n"] < MIN_SAMPLES:
        return None
    pos = [max(w, 0.0) for w in m["w"][:4]]
    total = sum(pos)
    if total <= 0:
        return None
    return {k: round(0.7 * v / total, 3) for k, v in zip(FEATURES[:4], pos)}


# ---------- aprendizaje por publicación ----------

def account_baseline(db, account_id: int, exclude: int) -> float:
    views = [p.views for p in db.scalars(select(Publication).where(
        Publication.account_id == account_id, Publication.id != exclude, Publication.views.is_not(None),
        Publication.status == "published"))]
    return float(statistics.median(views)) if len(views) >= 3 else float(PRIOR_MEDIAN_VIEWS)


def learn(state: AppState, pub_id: int) -> dict:
    with state.sessions.begin() as db:
        pub = db.get(Publication, pub_id)
        clip = db.get(Clip, pub.clip_id) if pub and pub.clip_id else None
        if pub is None or clip is None or pub.views is None:
            return {"skipped": True}
        baseline = account_baseline(db, pub.account_id, pub.id)
        win = pub.views >= baseline
        genes = (clip.score_detail or {}).get("genes", {})
        scopes = ["global"] + ([f"campaña:{pub.campaign_id}"] if pub.campaign_id else [])
        for gene, value in genes.items():
            for scope in scopes:
                row = db.scalar(select(StyleGene).where(StyleGene.gene == gene, StyleGene.value == str(value),
                                                        StyleGene.scope == scope))
                if row is None:
                    row = StyleGene(gene=gene, value=str(value), scope=scope, wins=1.0, losses=1.0, seen=0)
                    db.add(row)
                if win:
                    row.wins += 1
                else:
                    row.losses += 1
                row.updated_at = utcnow()
        record(db, "worker", "learning.result", publication_id=pub_id, views=pub.views,
               baseline=round(baseline), win=win)
    model = update_model(load_model(state), features_of(clip), int(win))
    with state.sessions.begin() as db:
        put_secret(db, state.vault, "app:learning", "model", json.dumps(model))
    return {"win": win, "baseline": baseline}


def make_metrics_handler(state: AppState, http: httpx.AsyncClient | None = None):
    client = http or httpx.AsyncClient(timeout=30)

    async def handle(payload: dict[str, Any]) -> dict[str, Any]:
        with state.sessions() as db:
            pub = db.get(Publication, payload["publication_id"])
            acc = db.get(Account, pub.account_id) if pub else None
            camp = db.get(Campaign, pub.campaign_id) if pub and pub.campaign_id else None
        if pub is None or acc is None or pub.status != "published" or not pub.external_id:
            return {"skipped": "sin publicación real"}
        if acc.platform != "youtube":
            return {"skipped": "métricas de Instagram llegan con su publicador"}
        with state.sessions() as db:
            cid = get_secret(db, state.vault, "app:youtube", "client_id")
            sec = get_secret(db, state.vault, "app:youtube", "client_secret")
            refresh = get_secret(db, state.vault, f"account:{acc.id}", "refresh_token")
        if not (cid and sec and refresh):
            raise PermanentError("La cuenta de YouTube no está conectada")
        token = await youtube.access_token(client, cid, sec, refresh)
        r = await client.get("https://www.googleapis.com/youtube/v3/videos",
                             params={"part": "statistics", "id": pub.external_id},
                             headers={"Authorization": f"Bearer {token}"})
        r.raise_for_status()
        items = r.json().get("items", [])
        stats = items[0].get("statistics", {}) if items else {}
        views = int(stats.get("viewCount", 0) or 0)
        avg_pct = None
        if payload["hours"] >= 24:
            try:
                start = (pub.created_at or datetime.now(UTC)).date().isoformat()
                a = await client.get("https://youtubeanalytics.googleapis.com/v2/reports", params={
                    "ids": "channel==MINE", "startDate": start, "endDate": datetime.now(UTC).date().isoformat(),
                    "metrics": "views,averageViewPercentage", "filters": f"video=={pub.external_id}"},
                    headers={"Authorization": f"Bearer {token}"})
                rows = a.json().get("rows") if a.status_code == 200 else None
                if rows:
                    avg_pct = float(rows[0][1])
            except (httpx.HTTPError, ValueError, IndexError):
                avg_pct = None
        earnings = estimate_earnings(views, acc.platform, camp)
        with state.sessions.begin() as db:
            db.add(PublicationMetric(publication_id=pub.id, hours=payload["hours"], views=views,
                                     likes=int(stats.get("likeCount", 0) or 0),
                                     comments=int(stats.get("commentCount", 0) or 0),
                                     avg_view_pct=avg_pct, earnings=earnings))
            db.get(Publication, pub.id).views = views
        result: dict[str, Any] = {"views": views, "earnings": earnings}
        if payload["hours"] == LEARN_AT:
            result["learning"] = learn(state, pub.id)
        return result

    return handle


# ---------- termómetro e informes ----------

def spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 5:
        return None

    def ranks(v: list[float]) -> list[float]:
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        for pos, i in enumerate(order):
            r[i] = pos
        return r

    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return round(num / den, 3) if den else None


def earnings_summary(state: AppState, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    with state.sessions() as db:
        rows = db.execute(select(Publication, Account).join(Account, Publication.account_id == Account.id)
                          .where(Publication.status == "published")).all()
        camps = {c.id: c for c in db.scalars(select(Campaign))}
        latest: dict[int, PublicationMetric] = {}
        for m in db.scalars(select(PublicationMetric).order_by(PublicationMetric.at)):
            latest[m.publication_id] = m
        daily: dict[str, int] = {}
        prev: dict[int, int] = {}
        for m in db.scalars(select(PublicationMetric).where(PublicationMetric.at >= now - timedelta(days=14))
                            .order_by(PublicationMetric.at)):
            day = m.at.date().isoformat() if m.at.tzinfo else m.at.replace(tzinfo=UTC).date().isoformat()
            gained = max(0, m.views - prev.get(m.publication_id, 0))
            prev[m.publication_id] = m.views
            daily[day] = daily.get(day, 0) + gained
        by_campaign: dict[str, float] = {}
        by_account: dict[str, float] = {}
        month_total = 0.0
        scores, ratios, top = [], [], []
        for pub, acc in rows:
            m = latest.get(pub.id)
            earn = (m.earnings if m else None) or 0.0
            created = pub.created_at if pub.created_at.tzinfo else pub.created_at.replace(tzinfo=UTC)
            if created >= month_start:
                month_total += earn
            if pub.campaign_id in camps:
                name = camps[pub.campaign_id].name
                by_campaign[name] = by_campaign.get(name, 0) + earn
            by_account[acc.handle] = by_account.get(acc.handle, 0) + earn
            if pub.clip_id and pub.views is not None:
                clip = db.get(Clip, pub.clip_id)
                if clip is not None:
                    scores.append(clip.score)
                    ratios.append(math.log1p(pub.views))
            top.append({"title": pub.title, "views": pub.views or 0, "earnings": round(earn, 2), "url": pub.url,
                        "account": acc.handle})
    model = load_model(state)
    days = [(now - timedelta(days=13 - i)).date().isoformat() for i in range(14)]
    return {
        "month_estimated": round(month_total, 2),
        "by_campaign": {k: round(v, 2) for k, v in sorted(by_campaign.items(), key=lambda kv: -kv[1])},
        "by_account": {k: round(v, 2) for k, v in sorted(by_account.items(), key=lambda kv: -kv[1])},
        "views_daily": [{"day": d, "views": daily.get(d, 0)} for d in days],
        "views_today": daily.get(now.date().isoformat(), 0),
        "top": sorted(top, key=lambda t: -t["views"])[:10],
        "thermometer": {"spearman": spearman(scores, ratios), "samples": len(scores),
                        "model_samples": model["n"], "weights": learned_weights(state)},
        "published": len(rows),
    }


def weekly_report_text(state: AppState) -> str:
    s = earnings_summary(state)
    week = sum(d["views"] for d in s["views_daily"][-7:])
    best = s["top"][0] if s["top"] else None
    lines = [
        "📊 ClipForge — informe semanal",
        f"Vistas últimos 7 días: {week:,}".replace(",", "."),
        f"Ganancia estimada este mes: ${s['month_estimated']:.2f}",
        f"Publicaciones reales: {s['published']}",
    ]
    if best:
        lines.append(f"Mejor clip: {best['title'][:60]} ({best['views']:,} vistas)".replace(",", "."))
    t = s["thermometer"]
    if t["spearman"] is not None:
        lines.append(f"Acierto del puntaje (Spearman): {t['spearman']}")
    return "\n".join(lines)
