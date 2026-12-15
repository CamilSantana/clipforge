"""Reglas que no se cumplen solas: se listan y la campaña espera el check de limo."""

from clipforge.campaigns.manual import MATERIAL_TASK, manual_pending, manual_rules
from clipforge.storage.models import Campaign


def test_detects_manual_tasks():
    brief = "Put the link in bio. Post from dedicated pages. Set each clip to the official sound. US audience only."
    tasks = manual_rules({"source_channels": ["https://www.youtube.com/@x"]}, brief)
    assert any("bio" in t for t in tasks) and any("dedicadas" in t for t in tasks)
    assert any("sonido" in t for t in tasks) and any("público" in t for t in tasks)
    assert MATERIAL_TASK not in tasks
    assert manual_rules({"source_channels": ["https://www.youtube.com/@x"]}, "Clip the best moments.") == []
    assert MATERIAL_TASK in manual_rules({}, "Clip the best moments.")
    assert manual_pending({}, "Clip the best moments.", has_material=True) == []


def test_ack_endpoint_unblocks_and_resets_when_tasks_change(client, state):
    with state.sessions.begin() as db:
        db.add(Campaign(source="manual", external_id="m1", name="M", joined=True,
                        rules={"source_channels": ["https://www.youtube.com/@x"]}, brief_text="Link in bio."))
    with state.sessions() as db:
        cid = db.query(Campaign).one().id
    c = client.get(f"/api/campaigns/{cid}").json()
    assert c["manual_pending"] and c["manual_rules"]
    r = client.post(f"/api/campaigns/{cid}/manual-ack", json={"done": True})
    assert r.status_code == 200 and r.json()["manual_pending"] is False
    with state.sessions.begin() as db:
        db.get(Campaign, cid).brief_text = "Link in bio. Join our Discord."
    assert client.get(f"/api/campaigns/{cid}").json()["manual_pending"] is True


def test_material_links_and_drive_folder():
    import asyncio

    import httpx

    from clipforge.campaigns import material
    m = material.material_links("Assets: https://drive.google.com/drive/folders/1AbCdEfGhIjKlMnOp?usp=sharing and "
                                "https://drive.google.com/file/d/1ZyXwVuTsRqPoNm/view and https://cdn.x.com/a.mp4.")
    assert m["folders"] == ["1AbCdEfGhIjKlMnOp"] and len(m["files"]) == 2
    html = ('<a href="https://drive.google.com/file/d/AAA111aaa222/view?usp=drive_web"><div class="flip-entry-title">clip1.mp4</div></a>'
            '<a href="https://drive.google.com/file/d/BBB111bbb222/view"><div class="flip-entry-title">brief.pdf</div></a>')
    http = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=html)))
    import clipforge.campaigns.material as mm
    mm.check_public_host = lambda h: None
    vids = asyncio.run(material.drive_folder_videos("1AbCdEfGhIjKlMnOp", http=http))
    assert vids == ["https://drive.google.com/file/d/AAA111aaa222/view"]


def test_full_brief_read_and_material_scan(state):
    import asyncio

    from clipforge.campaigns.source_scan import scan
    from clipforge.campaigns.sync import read_full_briefs
    from clipforge.storage.models import SourceVideo
    with state.sessions.begin() as db:
        db.add(Campaign(source="contentrewards", external_id="u-1", name="BOXABL", joined=True, status="active",
                        brief_text="Clip the best moments.", rules={}))

    async def reader(data_dir, url):
        return {"text": "Resources: approved footage below.", "links": ["https://drive.google.com/file/d/1ZyXwVuTsRqPoNm/view"]}

    assert asyncio.run(read_full_briefs(state, None, reader=reader))["read"] == 1
    with state.sessions() as db:
        c = db.query(Campaign).one()
        assert c.rules.get("full_brief") and "drive.google.com" in c.brief_text
        assert manual_pending(c.rules, c.brief_text) == []  # el material ya está: nada que hacer
    res = asyncio.run(scan(state, folder_lister=lambda f: []))
    assert res["added"] == 1
    with state.sessions() as db:
        assert db.query(SourceVideo).one().kind == "url"


def test_detect_joined_from_my_campaigns(state):
    import asyncio

    from clipforge.campaigns.sync import detect_joined
    with state.sessions.begin() as db:
        db.add(Campaign(source="contentrewards", external_id="a", name="BOXABL", status="active", joined=False))
        db.add(Campaign(source="contentrewards", external_id="b", name="Tom Segura Clips", status="active", joined=False))

    async def page_text(d):
        return "Mis campañas\nBOXABL\n$3 CPM\nTom Segura Clips"

    async def reader(d, url):
        return {"text": "", "links": [], "joined": url.endswith("/a")}

    assert asyncio.run(detect_joined(state, page_text=page_text, reader=reader)) == ["BOXABL"]
    with state.sessions() as db:
        assert {c.external_id: c.joined for c in db.query(Campaign)} == {"a": True, "b": False}


def test_page_joined_with_glued_text():
    from clipforge.campaigns.cr_submitter import page_joined, page_platforms
    assert page_joined("Asset links in the guidelines.Mostrar másSe unióLanzada hace 1 semanaEnviar clip")
    assert not page_joined("Todas las campañasUnirse a la campañafenrirbrainx Aceptando clips")
    assert page_platforms("CPMEnviar clipTikTokPor cada 1K visualizaciones$2,00Pago mínimo"
                          "InstagramPor cada 1K visualizaciones$1,50Pago") == {"tiktok": 2.0, "instagram": 1.5}


def test_detect_joined_creates_unlisted_campaign(state):
    import asyncio

    from clipforge.campaigns.sync import detect_joined
    ext = "11111111-2222-3333-4444-555555555555"

    async def page_text(d):
        return {"text": "Se unió\nTurning GTA Characters Into Cash", "ids": [ext]}

    async def reader(d, url):
        return {"text": "Clip GTA gameplay from my channel. YouTubePor cada 1K visualizaciones$1,50",
                "links": [], "joined": True, "title": "Turning GTA Characters Into Cash"}

    assert asyncio.run(detect_joined(state, page_text=page_text, reader=reader)) == [
        "Turning GTA Characters Into Cash"]
    with state.sessions() as db:
        c = db.query(Campaign).one()
        assert (c.external_id, c.joined, c.status, c.cpm) == (ext, True, "active", {"youtube": 1.5})


def test_full_brief_reveals_ugc_excludes(state):
    import asyncio

    from clipforge.campaigns.sync import read_full_briefs
    with state.sessions.begin() as db:
        db.add(Campaign(source="contentrewards", external_id="g", name="Turning GTA Characters Into Cash",
                        status="active", joined=True))

    async def reader(d, url):
        return {"text": "Make short videos about Lucia. 5 proven formats and end card provided.", "links": [],
                "joined": True}

    sent = []

    async def notify(t):
        sent.append(t)

    assert asyncio.run(read_full_briefs(state, None, notify, reader=reader)) == {"read": 0}
    with state.sessions() as db:
        assert db.query(Campaign).one().status == "excluded"
    assert sent


def test_drive_subfolders_and_google_doc_links():
    import asyncio

    import httpx

    import clipforge.campaigns.material as mm
    mm.check_public_host = lambda h: None
    pages = {
        "ROOT000000": '<a href="https://drive.google.com/drive/folders/SUB0000000"><div class="flip-entry-title">Footage</div></a>',
        "SUB0000000": '<a href="https://drive.google.com/file/d/VID1111111/view?usp=x"><div class="flip-entry-title">show.mp4</div></a>'
                      '<a href="https://drive.google.com/file/d/IMG2222222/view"><div class="flip-entry-title">logo.png</div></a>',
    }

    def api(req):
        if "embeddedfolderview" in req.url.path:
            return httpx.Response(200, text=pages.get(req.url.params["id"], ""))
        if "/export" in req.url.path:
            return httpx.Response(200, headers={"content-type": "text/html"}, text=(
                '<html><style>p{}</style><p><span>F</span><span>ootage: Approved folder only </span><a href="https://www.google.com/url?q='
                'https://drive.google.com/drive/folders/ROOT000000&amp;sa=D">HERE</a></p><p>#cmas</p></html>'))
        return httpx.Response(404)

    http = httpx.AsyncClient(transport=httpx.MockTransport(api))
    assert asyncio.run(mm.drive_folder_videos("ROOT000000", http=http)) == [
        "https://drive.google.com/file/d/VID1111111/view"]
    doc = asyncio.run(mm.google_doc("D" * 30, http=http))
    assert "Approved folder only" in doc["text"] and "p{}" not in doc["text"]
    assert doc["links"] == ["https://drive.google.com/drive/folders/ROOT000000"]


def test_analytics_and_tier1_are_manual_and_bad_mentions_dropped():
    from clipforge.campaigns.manual import manual_rules
    from clipforge.campaigns.rules import Rules, sanitize
    tasks = manual_rules({"source_channels": ["x"]}, "Audience: Tier 1 majority. Submit video analytics after 1,500 views.")
    assert any("analíticas" in t for t in tasks) and any("público" in t for t in tasks)
    r = sanitize(Rules(required_mentions=["@The Clip Ship", "@clipship"]))
    assert r.required_mentions == ["@clipship"]


def test_full_brief_drops_site_header_and_reads_doc(state):
    import asyncio

    from clipforge.campaigns.sync import read_full_briefs
    with state.sessions.begin() as db:
        db.add(Campaign(source="contentrewards", external_id="m", name="Mumford Live", joined=True, status="active"))

    async def reader(d, url):
        return {"text": "Todas las campañasEnviar clipfenrirbrainxThe Clip ShipMumford Live Clip the live performance.",
                "links": ["https://docs.google.com/document/d/" + "A" * 30 + "/edit"], "joined": True}

    async def doc_reader(did):
        return {"text": "Footage: approved folder", "links": ["https://drive.google.com/drive/folders/FOLDER12345"]}

    assert asyncio.run(read_full_briefs(state, None, reader=reader, doc_reader=doc_reader))["read"] == 1
    with state.sessions() as db:
        b = db.query(Campaign).one().brief_text
    assert "fenrirbrainx" not in b and "Footage: approved folder" in b and "FOLDER12345" in b


def test_negated_rules_are_not_tasks():
    from clipforge.campaigns.manual import manual_rules
    ow = ("Launch date: Dec 7 ✔ You do not need a dedicated page for this campaign. You can post on any page. "
          "Clip the trailer from https://drive.google.com/drive/folders/abc")
    assert not any("dedicadas" in t for t in manual_rules({}, ow))
    mcoc = ("Post from a gaming account: most of your recent posts should be about games. New accounts are fine. "
            "No Roblox-dedicated accounts, and no random or non-gaming accounts. "
            "Questions? Ask in the BloxClips Discord, linked at the bottom. https://drive.google.com/drive/folders/x")
    tasks = manual_rules({}, mcoc)
    assert not any("dedicadas" in t or "Discord" in t for t in tasks)
    bb = "Post them across dedicated Backyard Breaks pages. Join our Discord to get the clips. https://drive.google.com/drive/folders/y"
    tasks = manual_rules({}, bb)
    assert any("dedicadas" in t for t in tasks) and any("Discord" in t for t in tasks)
