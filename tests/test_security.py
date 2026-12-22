"""Synthetic integration tests. Never use a developer's .env or Discogs account."""
from io import BytesIO
import secrets
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from openpyxl import load_workbook
import pytest

import main
import web_security

with patch.object(main, "load_settings", return_value=("", "fixture", "GB")), patch.dict(
    "os.environ", {}, clear=True
):
    import app


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(app, "JOBS", {})
    monkeypatch.setattr(app, "GROUP_CACHE", {})
    with TestClient(app.app, base_url="http://127.0.0.1:8000") as browser:
        yield browser


def test_local_boundary(client):
    assert app.HOST == "127.0.0.1"
    assert client.get("/").status_code == 200
    assert client.get("/", headers={"host": "untrusted.invalid"}).status_code == 400
    assert client.get("/.env").status_code == 404
    assert client.post("/api/search", headers={"origin": "https://untrusted.invalid"}).status_code == 403
    assert client.post("/api/search", content=b"x" * 8388609).status_code == 413


def test_lan_requires_https_and_authentication(monkeypatch):
    monkeypatch.setenv("DISCOGS_LAN_IP", "192.168.0.10")
    monkeypatch.delenv("DISCOGS_LAN_PASSWORD", raising=False)
    with pytest.raises(ValueError):
        web_security.listener()
    password = secrets.token_urlsafe(32)
    monkeypatch.setenv("DISCOGS_LAN_PASSWORD", password)
    monkeypatch.setenv("DISCOGS_TLS_CERT", "fixture.crt")
    monkeypatch.setenv("DISCOGS_TLS_KEY", "fixture.key")
    host, tls, auth = web_security.listener()
    assert tls["ssl_keyfile"] == "fixture.key"
    service = FastAPI()
    web_security.protect(service, host, auth)
    with TestClient(service) as c:
        assert c.get(f"http://{host}/docs").status_code == 403
        assert c.get(f"https://{host}/docs").status_code == 401
        assert c.get(f"https://{host}/docs", auth=("discogs", password)).status_code == 200


def test_export_literal_values(client, tmp_path, monkeypatch):
    monkeypatch.setattr(app, "EXPORTS_DIR", tmp_path)
    good = "https://www.discogs.com/sell/item/123"
    variants = [{"listing_url": url} for url in ["file:///ignored", good]]
    album = {"label": "=1+1", "variants": variants}
    result = client.post("/api/export", json={"sellers": [{"seller": "=2+2", "albums": [album]}]})
    assert result.status_code == 200
    assert str(tmp_path) not in result.headers["X-Export-Path"]
    sheet = load_workbook(BytesIO(result.content)).active
    assert sheet["C2"].value == "=1+1"
    assert sheet["C2"].data_type == sheet["A2"].data_type == "s"
    assert sheet["K2"].hyperlink is None
    assert sheet["K3"].hyperlink.target == good


def test_search_limits_and_expiry(client, monkeypatch):
    wants = [{"basic_information": {"id": 1, "master_id": 123, "title": "Test"}}]
    monkeypatch.setattr(main, "fetch_all_wantlist", lambda *_: wants)
    group = client.get("/api/wantlist").json()["groups"][0]
    request = {"sellers": ["fixture"], "selections": [{"group_id": group["id"], "release_ids": [1]}]}
    app.JOBS["busy"] = {"status": "running"}
    assert client.post("/api/search", json=request).status_code == 429
    app.JOBS.clear()
    monkeypatch.setattr(main, "build_results", lambda *args, **kwargs: [])
    with patch("app.threading.Thread.start", autospec=True, side_effect=lambda thread: thread.run()):
        job = app.api_search(app.SearchRequest(**request))["job_id"]
    assert client.get("/api/search/" + job).json()["status"] == "done"
    app.JOBS[job]["finished"] -= 1801
    app.expire_jobs()
    assert client.get("/api/search/" + job).status_code == 404


def test_request_budget():
    service = FastAPI()
    web_security.protect(service, "127.0.0.1", None)

    @service.post("/query")
    def query():
        return {}

    with TestClient(service, base_url="http://localhost") as browser:
        for _ in range(20):
            assert browser.post("/query", json={}).status_code == 200
        assert browser.post("/query", json={}).status_code == 429


def test_exception_text_stays_private(client, monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("private upstream diagnostic")

    monkeypatch.setattr(main, "build_results", fail)
    app.JOBS["fixture"] = {"messages": [], "status": "running", "total_selected": 1, "records": None}
    app._run_search_job("fixture", [], [])
    result = client.get("/api/search/fixture")
    assert result.json()["status"] == "error"
    assert "private upstream diagnostic" not in result.text
