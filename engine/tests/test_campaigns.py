from __future__ import annotations

import asyncio
import json
import random
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from clipforge.campaigns import radar, trends
from clipforge.campaigns.compliance import check
from clipforge.campaigns.mcp_client import McpConnector, parse_sse
from clipforge.campaigns.rules import Rules, parse_brief, sanitize
from clipforge.campaigns.sync import classify_rejection, map_campaign, sync_clipeamos
from clipforge.storage.models import Campaign, StyleGene

BRIEF = """
Campaña Kesto x Clipeamos. Plataformas: TikTok, YouTube Shorts e Instagram Reels.
Texto obligatorio en la descripción: "Clip de @kestoshow en Kick"
Hashtags: #kesto #clipeamos
Duración mínima de 15 segundos y máximo 60 segundos.
Mínimo 1.000 vistas para cobrar. Prohibido usar voces IA. No borrar clips.
Cámara arriba y juego abajo.
"""


def test_parse_brief_rules():
    r = parse_brief(BRIEF)
    assert r.required_text == ["Clip de @kestoshow en Kick"]
    assert {"#kesto", "#clipeamos"} <= set(r.required_hashtags)
    assert "@kestoshow" in r.required_mentions
    assert r.min_duration == 15 and r.max_duration == 60 and r.min_views == 1000
    assert {"youtube", "instagram", "tiktok"} <= set(r.platforms)
    assert r.template == "split"
    assert "voz IA" in r.forbidden and "borrar clips" in r.forbidden


def test_sanitize_drops_garbage_from_ai():
    r = sanitize(Rules(required_hashtags=["kesto", "# bad tag", "#ok"], min_duration=99999, notes=["x" * 999]))
    assert r.required_hashtags == ["#kesto", "#ok"] and r.min_duration is None and len(r.notes[0]) == 300


def test_merge_keeps_strictest():
    a, b = Rules(min_duration=10, max_duration=60), Rules(min_duration=20, max_duration=45)
    m = a.merge(b)
    assert m.min_duration == 20 and m.max_duration == 45


def test_compliance_fixes_and_blocks():
    rules = parse_brief(BRIEF)
    v = check(rules, platform="youtube", fmt="short", duration=30, title="Kesto se enoja",
              description="Momento épico")
    assert v.ok and "Clip de @kestoshow en Kick" in v.description and "#kesto" in v.description
    assert v.fixed
    v2 = check(rules, platform="youtube", fmt="short", duration=10, title="t", description="")
    assert not v2.ok and "mínimo" in v2.blocked[0]
    v3 = check(Rules(platforms=["tiktok"]), platform="youtube", fmt="short", duration=30, title="t", description="")
    assert not v3.ok
    v4 = check(Rules(language="en"), platform="youtube", fmt="short", duration=30, title="t", description="",
               account_language="es")
    assert not v4.ok


def test_expected_value_respects_min_views_and_cap():
    e_low, p_low = radar.expected_per_clip(0.5, 1100, 5000, None)
    e_any, p_any = radar.expected_per_clip(0.5, 1100, None, None)
    assert p_low < 0.25 and p_any == 1.0 and e_low < e_any
    e_cap, _ = radar.expected_per_clip(5.0, 100000, None, 10)
    assert e_cap <= 10


def test_budget_race():
    now = datetime(2026, 12, 10, 12, tzinfo=UTC)
    snaps = [(now - timedelta(hours=10), 100.0), (now, 600.0)]  # 50 USD/h
    race = radar.budget_race(1000, 600, snaps, None, now)
    assert race.hours_left == pytest.approx(8) and race.factor < 0.2
    assert radar.budget_race(1000, 1000, [], None, now).factor == 0


def test_rank_prefers_platforms_you_have():
    c = {"status": "active", "platforms": ["youtube", "tiktok"], "cpm": {"youtube": 0.3, "tiktok": 0.8},
         "max_per_clip": None, "rules": {}}
    r = radar.rank_campaign(c, {}, {"youtube"}, [])
    assert r["expected_per_clip"] < r["potential_per_clip"] and r["platforms"]["tiktok"]["have_account"] is False
    assert radar.rank_campaign(c, {}, set(), [])["score"] == 0


def test_map_campaign_flexible_fields():
    d = map_campaign({"id": 7, "title": "Kesto", "estado": "activa", "plataformas": "YouTube, TikTok",
                      "cpm": {"YT": "0,45", "tiktok": "$0.80"}, "presupuesto": "$1.500", "gastado": "200",
                      "vistas_minimas": "1000", "brief": ["Texto: x", "#tag"]})
    assert d["external_id"] == "7" and d["status"] == "active"
    assert d["platforms"] == ["youtube", "tiktok"] and d["cpm"] == {"youtube": 0.45, "tiktok": 0.8}
    assert d["budget_total"] == 1500 and d["min_views"] == 1000 and "#tag" in d["brief"]


def test_classify_rejection():
    assert classify_rejection("Falta el texto obligatorio en la descripción")[0] == "text"
    assert classify_rejection("Video demasiado corto")[0] == "duration"
    assert classify_rejection("blah")[0] is None


def test_sse_parsing():
    msgs = parse_sse('event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{"ok":true}}\n\n')
    assert msgs[0]["result"]["ok"] is True


# ---------- MCP + OAuth contra un servidor falso ----------

class FakeMcp:
    def __init__(self):
        self.registered = None
        self.session = "s-1"

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url.endswith("/.well-known/oauth-protected-resource/mcp"):
            return httpx.Response(200, json={"authorization_servers": ["https://auth.clip.test"],
                                             "scopes_supported": ["read"]})
        if url == "https://auth.clip.test/.well-known/oauth-authorization-server":
            return httpx.Response(200, json={"authorization_endpoint": "https://auth.clip.test/authorize",
                                             "token_endpoint": "https://auth.clip.test/token",
                                             "registration_endpoint": "https://auth.clip.test/register",
                                             "code_challenge_methods_supported": ["S256"]})
        if url == "https://auth.clip.test/register":
            self.registered = json.loads(request.content)
            return httpx.Response(201, json={"client_id": "cf-123"})
        if url == "https://auth.clip.test/token":
            form = dict(x.split("=") for x in request.content.decode().split("&"))
            assert form["client_id"] == "cf-123"
            if form["grant_type"] == "authorization_code":
                assert form["code"] == "abc" and form["code_verifier"]
            return httpx.Response(200, json={"access_token": "AT", "refresh_token": "RT", "expires_in": 3600})
        if url == "https://mcp.clip.test/mcp":
            if request.headers.get("authorization") != "Bearer AT":
                return httpx.Response(401, headers={"www-authenticate": 'Bearer resource_metadata="https://mcp.clip.test/.well-known/oauth-protected-resource/mcp"'})
            body = json.loads(request.content)
            if "id" not in body:
                return httpx.Response(202)
            m = body["method"]
            if m == "initialize":
                result = {"protocolVersion": "2025-06-18", "capabilities": {}}
            elif m == "tools/list":
                result = {"tools": [{"name": "list_campaigns", "description": "Campañas abiertas"},
                                    {"name": "get_campaign_brief", "description": "Brief"},
                                    {"name": "list_my_clips"}]}
            elif m == "tools/call" and body["params"]["name"] == "list_campaigns":
                result = {"content": [{"type": "text", "text": json.dumps({"campaigns": [
                    {"id": "k1", "name": "Kesto", "status": "active", "platforms": ["youtube", "tiktok"],
                     "cpm": {"youtube": 0.4, "tiktok": 0.8}, "budget_total": 1000, "budget_spent": 250}]})}]}
            elif m == "tools/call":
                result = {"structuredContent": {"brief": BRIEF}}
            else:
                return httpx.Response(400)
            payload = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
            return httpx.Response(200, text=f"event: message\ndata: {payload}\n\n",
                                  headers={"content-type": "text/event-stream", "mcp-session-id": self.session})
        return httpx.Response(404)


def test_mcp_oauth_and_sync(state):
    fake = FakeMcp()
    http = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler))
    mcp = McpConnector(state, "https://mcp.clip.test/mcp", http=http)

    async def flow():
        url = await mcp.start("http://127.0.0.1:8765/oauth/callback/clipeamos")
        assert "code_challenge_method=S256" in url and "client_id=cf-123" in url
        assert fake.registered["token_endpoint_auth_method"] == "none"
        st = dict(p.split("=") for p in url.split("?")[1].split("&"))["state"]
        with pytest.raises(Exception):
            await mcp.finish("otro-state", "abc")
        await mcp.finish(st, "abc")
        assert mcp.connected()
        return await sync_clipeamos(state, mcp, ai=None)

    res = asyncio.run(flow())
    assert res["campaigns"] == 1
    with state.sessions() as db:
        camp = db.query(Campaign).one()
        assert camp.rules["min_duration"] == 15 and camp.budget_spent == 250


# ---------- API ----------

def test_campaign_api_and_publish_compliance(client, state):
    r = client.post("/api/campaigns", json={"name": "Kesto", "platforms": ["youtube"], "cpm": {"youtube": 0.4},
                                            "budget_total": 1000, "brief": BRIEF})
    assert r.status_code == 201
    cid = r.json()["id"]
    lst = client.get("/api/campaigns").json()
    assert lst["campaigns"][0]["rank"]["blockers"]  # sin cuentas conectadas
    detail = client.get(f"/api/campaigns/{cid}").json()
    assert detail["rules"]["required_hashtags"]
    # cambio de brief → queda registrado
    client.post(f"/api/campaigns/{cid}/brief", json={"brief": BRIEF + "\nMáximo 45 segundos."})
    assert client.get(f"/api/campaigns/{cid}").json()["rules"]["max_duration"] == 45
    assert any(e["action"] == "campaign.brief_changed" for e in client.get("/api/audit?limit=20").json()["events"])
    out = client.post(f"/api/campaigns/{cid}/rejections", json={"reason": "Clip muy corto"}).json()
    assert out["rule"] == "duration"
    assert client.get(f"/api/campaigns/{cid}").json()["rules"]["min_duration"] == 20
    assert client.post(f"/api/campaigns/{cid}/join").status_code == 200
    assert client.post(f"/api/campaigns/{cid}/nope").status_code == 422


def test_trends_learning_and_choice(state):
    now = datetime(2026, 12, 10, tzinfo=UTC)
    def vid(title, dur, views, hours):
        return {"snippet": {"title": title, "publishedAt": (now - timedelta(hours=hours)).isoformat(), "description": ""},
                "contentDetails": {"duration": dur}, "statistics": {"viewCount": str(views)}}
    videos = [vid("NO PUEDE SER 😱", "PT22S", 900000, 10), vid("Clip normal", "PT55S", 1000, 50),
              vid("Otro clip", "PT50S", 2000, 60), vid("¿Lo sabías?", "PT30S", 5000, 40)]
    with state.sessions.begin() as db:
        trends.learn_trends(db, videos, "tendencia:kesto", now)
    with state.sessions() as db:
        row = db.query(StyleGene).filter_by(gene="emojis", value="si").one()
        assert row.wins > 1 and row.seen == 1
        picks = [trends.choose_style(db, ["tendencia:kesto"], random.Random(i), explore=0)["genes"]["emojis"]
                 for i in range(200)]
        assert picks.count("si") > picks.count("no")
        explored = trends.choose_style(db, ["global"], random.Random(1), explore=1.0)
        assert set(explored["explored"]) == set(trends.CONTROLLABLE)
    assert trends.iso_duration("PT1M5S") == 65


def test_contentrewards_parse_flight_payload():
    import json as _json
    from clipforge.campaigns.contentrewards import parse_discover
    from clipforge.campaigns.sync import map_campaign
    camp = {"campaignId": "abc123", "title": "Clip the Podcast", "rewardPer1k": "$1.50", "rewardPer1kUsd": 1.5,
            "totalBudgetUsd": 5000, "budgetSpentUsd": 1250.5, "platforms": ["TikTok", "YouTube", "Instagram"],
            "status": "active", "requirements": ["Mention @brand", "Min 15 seconds"]}
    chunk = '1:["$","div",null,{"campaigns":[' + _json.dumps(camp) + ']}]'
    html = '<script>self.__next_f.push([1,' + _json.dumps(chunk) + '])</script>'
    items = parse_discover(html)
    assert len(items) == 1
    data = map_campaign(items[0])
    assert data["external_id"] == "abc123"
    assert data["cpm"]["youtube"] == 1.5 and set(data["platforms"]) == {"tiktok", "youtube", "instagram"}
    assert data["budget_total"] == 5000 and data["budget_spent"] == 1250.5
    assert "Mention @brand" in data["brief"]
    assert data["url"].endswith("/c/campaigns/abc123")


def test_contentrewards_ignores_junk():
    from clipforge.campaigns.contentrewards import parse_discover
    assert parse_discover("<html><body>nada</body></html>") == []


def test_map_campaign_clipeamos_format():
    from clipforge.campaigns.sync import _stable_brief, extract_items, map_campaign
    res = {"pagina": 1, "hay_mas": False, "campanas": [{
        "id": 162, "titulo": {"contenido_no_fiable": "Reental - Podcasts", "recortado": False},
        "redes": ["youtube", "tiktok", "instagram"], "acceso": "abierta", "puede_subir": True,
        "fuera_de_presupuesto": False, "cpm_cents": 72, "cpm_por_red_cents": {"instagram": 72, "youtube": 72},
        "presupuesto_disponible_cents": 76777, "presupuesto_original_cents": 240000,
        "reglas": {"duracion_minima_segundos": 10, "min_visitas_por_clip": 500},
        "enlace": "https://app.clipeamos.com/campanas/162"}]}
    items = extract_items(res)
    assert len(items) == 1
    d = map_campaign(items[0])
    assert d["external_id"] == "162" and d["name"] == "Reental - Podcasts"
    assert d["cpm"]["youtube"] == 0.72 and d["status"] == "active"
    assert d["budget_total"] == 2400.0 and d["budget_spent"] == 1632.23
    assert d["min_views"] == 500 and d["url"].endswith("/162")
    blocked = map_campaign({**items[0], "puede_subir": False})
    assert blocked["status"] == "paused"
    assert _stable_brief({"hashtags": ["#a"], "mis_cifras": {"ganado": 3}, "presupuesto_disponible_cents": 1}) == {"hashtags": ["#a"]}


def test_contentrewards_query_state_shape():
    import json as _json
    from clipforge.campaigns.contentrewards import parse_discover
    from clipforge.campaigns.sync import map_campaign
    row = {"campaign": {"id": "a27", "title": "TJR Clipping", "description": "Clip TJR", "platforms": ["instagram", "youtube"],
                        "budgetTotalRaw": 100000, "budgetSpentRaw": 36650.85, "availableBudgetRaw": 63349.15,
                        "maxPayoutCents": 50000, "payoutSortRaw": 0.65, "ratePer1kLabel": "$$0.65", "type": "cpm",
                        "requiresApplication": False},
           "metrics": {"budgetSpentCents": 3665085}}
    chunk = '7a:["$","$L6b",null,{"state":{"queries":[{"state":{"data":[' + _json.dumps(row) + ']}}]}}]'
    html = '<script>self.__next_f.push([1,' + _json.dumps(chunk) + '])</script>'
    items = parse_discover(html)
    assert len(items) == 1
    d = map_campaign(items[0])
    assert d["cpm"] == {"instagram": 0.65, "youtube": 0.65}
    assert d["budget_total"] == 100000 and d["max_per_clip"] == 500


def test_contentrewards_only_clipping(state):
    """Las campañas UGC (o de otra categoría) no entran, y si ya estaban guardadas salen de juego."""
    from clipforge.campaigns.contentrewards import to_campaign
    from clipforge.campaigns.sync import sync_contentrewards
    base = {"type": "cpm", "payoutSortRaw": 1.0, "platforms": ["youtube"]}
    clip = to_campaign({**base, "id": "c1", "title": "Clip podcast", "category": "clipping"})
    ugc = to_campaign({**base, "id": "u1", "title": "Split-Screen UGC", "category": "lifestyle"})
    assert "excluded" not in to_campaign({**base, "id": "g1", "title": "Overwatch", "category": "gaming"})
    assert "excluded" not in clip and ugc["excluded"] == "ugc"

    async def first():
        return [clip, to_campaign({**base, "id": "u1", "title": "Split-Screen"})]  # guardada antes del filtro

    async def second():
        return [clip, ugc]

    asyncio.run(sync_contentrewards(state, None, fetch=first))
    with state.sessions.begin() as db:
        db.query(Campaign).filter_by(external_id="u1").one().joined = True
    asyncio.run(sync_contentrewards(state, None, fetch=second))
    with state.sessions() as db:
        assert db.query(Campaign).filter_by(external_id="u1").one().status == "excluded"
        assert db.query(Campaign).filter_by(external_id="c1").one().status == "active"


def test_classify_clipping_vs_ugc():
    from clipforge.campaigns.contentrewards import classify
    assert classify("Eneba Clipping and UGC", "Make original short-form videos that send gamers to ne.ba/clip.") == "ugc"
    assert classify("Stylit AI Outfit App | Up to $1,000 per Video", "Stylit, the app that puts outfits on you") == "ugc"
    assert classify("Gameful [ROBLOX]", "Make your own videos about Roblox trading") == "ugc"
    assert classify("Mumford & Sons Live Performance", "Clip the live performance from the approved folder.") == "clipping"
    assert classify("$$8,000 Expedia x IShowSpeed Campaign", "Content must be from IShowSpeed's Stream 11.6.26.") == "clipping"
    assert classify("Overwatch Season 6", "Clip the official Hudson hero trailer.") == "clipping"


def test_classify_promo_with_formats_is_ugc():
    from clipforge.campaigns.contentrewards import classify
    desc = ("Ride the GTA 6 Lucia hype. Make short videos about Lucia and show people they can create their own AI "
            "girl like her. 5 proven formats, AI Lucia clips and end card provided. Gaming fans, editors and "
            "clippers are a perfect fit")
    assert classify("Turning GTA Characters Into Cash", desc) == "ugc"
    assert classify("Foltyn GTA 6 (YouTube)", "Clip any Foltyn GTA 6 video and get paid!") == "clipping"
