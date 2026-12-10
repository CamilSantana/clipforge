import asyncio

from fastapi.testclient import TestClient

from clipforge.storage.models import Account


def add_account(state, platform="youtube"):
    with state.sessions.begin() as db:
        acc = Account(platform=platform, external_id=f"id-{platform}", handle=f"@test_{platform}")
        db.add(acc)
        db.flush()
        return acc.id


def test_requires_token(client):
    anon = TestClient(client.app, base_url="http://127.0.0.1")
    assert anon.get("/api/overview").status_code == 401
    assert anon.get("/api/overview", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_rejects_foreign_host_header(client):
    r = client.get("/api/overview", headers={"Host": "evil.example"})
    assert r.status_code == 421


def test_overview_defaults_to_dry_run(client):
    body = client.get("/api/overview").json()
    assert body["dry_run"] is True and body["you"]["scope"] == "admin"


def test_viewer_device_can_see_but_not_act(client):
    created = client.post("/api/devices", json={"name": "Cel de limo"}).json()
    viewer = TestClient(client.app, base_url="http://127.0.0.1",
                        headers={"Authorization": f"Bearer {created['token']}"})
    assert viewer.get("/api/overview").status_code == 200
    assert viewer.post("/api/control/pause").status_code == 403
    assert viewer.get("/api/audit").status_code == 403
    client.delete(f"/api/devices/{created['id']}")
    assert viewer.get("/api/overview").status_code == 401


def test_publication_path_traversal_is_blocked(client, state):
    acc = add_account(state)
    r = client.post("/api/publications", json={"account_id": acc, "video": "../../secret.mp4", "title": "x"})
    assert r.status_code == 422


def test_dry_run_publication_is_simulated_and_audited(client, state):
    acc = add_account(state)
    media = state.settings.data_dir / "media" / "clip1.mp4"
    media.write_bytes(b"\x00" * 10)
    r = client.post("/api/publications", json={"account_id": acc, "video": "clip1.mp4", "title": "Prueba"})
    assert r.status_code == 201 and r.json()["dry_run"] is True
    asyncio.run(state.worker.run_once())
    audit = client.get("/api/audit").json()
    assert audit["intact"] is True
    assert any(e["action"] == "publish.simulated" for e in audit["events"])


def test_format_must_match_platform(client, state):
    acc = add_account(state, "instagram")
    (state.settings.data_dir / "media" / "c.mp4").write_bytes(b"0")
    r = client.post("/api/publications", json={"account_id": acc, "video": "c.mp4", "title": "x", "format": "short"})
    assert r.status_code == 422


def test_audit_detects_tampering(client, state):
    from clipforge.audit import verify_chain
    from clipforge.storage.models import AuditEvent
    client.post("/api/control/pause")
    with state.sessions.begin() as db:
        ev = db.query(AuditEvent).order_by(AuditEvent.id.desc()).first()
        ev.action = "engine.resume"
    with state.sessions() as db:
        ok, broken = verify_chain(db)
    assert ok is False and broken is not None


def test_dashboard_is_served_without_escaping_its_folder(tmp_path):
    from clipforge.api.app import create_app
    from clipforge.config import Settings
    dash = tmp_path / "dash"
    dash.mkdir()
    (dash / "index.html").write_text("<html>spa</html>")
    (tmp_path / "secret.txt").write_text("no")
    app = create_app(Settings(data_dir=tmp_path / "cf", dashboard_dir=dash), start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        assert c.get("/").text == "<html>spa</html>"
        assert c.get("/cuentas").text == "<html>spa</html>"
        assert "no" != c.get("/..%2Fsecret.txt").text
        assert c.get("/api/nada").status_code in (401, 404)
        assert c.get("/").headers["x-frame-options"] == "DENY"


def test_backup_key_is_shown_once(client):
    first = client.post("/api/backup/setup")
    assert first.status_code == 200 and len(first.json()["backup_key"]) == 64
    assert client.post("/api/backup/setup").status_code == 409


def test_desktop_token_survives_restart(settings):
    from clipforge.api.app import create_app
    with TestClient(create_app(settings, start_worker=False), base_url="http://127.0.0.1"):
        first = settings.session_file.read_text()
    with TestClient(create_app(settings, start_worker=False), base_url="http://127.0.0.1") as c:
        assert settings.session_file.read_text() == first
        assert c.get("/api/overview", headers={"Authorization": f"Bearer {first}"}).status_code == 200
