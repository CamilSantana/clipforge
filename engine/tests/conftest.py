from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from clipforge.api.app import create_app
from clipforge.config import Settings


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Las pruebas no heredan la configuración real de Fenrir (p. ej. CLIPFORGE_DRY_RUN=false)."""
    import os
    for k in [k for k in os.environ if k.startswith("CLIPFORGE_")]:
        monkeypatch.delenv(k, raising=False)


@pytest.fixture()
def settings(tmp_path) -> Settings:
    return Settings(data_dir=tmp_path / "cf", min_free_disk_gb=1.0)


@pytest.fixture()
def client(settings):
    app = create_app(settings, start_worker=False)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        token = settings.session_file.read_text()
        c.headers["Authorization"] = f"Bearer {token}"
        yield c


@pytest.fixture()
def state(client):
    return client.app.state.cf
