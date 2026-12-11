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
