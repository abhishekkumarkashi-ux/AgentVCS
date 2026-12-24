"""Navigation and browser authentication regressions."""

import pytest

from fastapi.testclient import TestClient

from server.config import analysis_checkout_path, repository_checkout_path, resolved_repositories_root
from server.main import create_app


def test_pages_are_independent(tmp_path):
    client = TestClient(create_app(str(tmp_path / "pages.db")))
    markers = {
        "/dashboard": "claim-search",
        "/dashboard/analysis": "graph-language-filter",
        "/dashboard/tasks": "orch-plan-form",
        "/dashboard/history": "scrubber",
        "/dashboard/forecast": "forecast-matrix",
    }
    for path, marker in markers.items():
        response = client.get(path)
        assert response.status_code == 200
        assert "script-src 'self'" in response.headers["content-security-policy"]
        assert response.headers["cache-control"] == "no-store"
        for url, other in markers.items():
            assert f'href="{url}"' in response.text
            assert (f'id="{other}"' in response.text) == (other == marker)
    assert client.get("/dashboard/invalid").status_code == 404


def test_browser_session_requires_nonce_and_live_token(tmp_path, monkeypatch):
    app = create_app(str(tmp_path / "browser.db"))
    client = TestClient(app, base_url="https://testserver")
    core = app.state.service
    admin, token = core.create_human("admin", is_admin=True)
    _, member = core.create_human("member")
    assert client.post("/dashboard/session").status_code == 401

    def login(value):
        response = client.post("/dashboard/session", headers={"Authorization": f"Bearer {value}"})
        assert response.status_code == 200
        assert "HttpOnly" in response.headers["set-cookie"]
        assert "Secure" in response.headers["set-cookie"]
        assert "samesite=strict" in response.headers["set-cookie"].lower()
        return {"X-Dashboard-Session": response.json()["nonce"]}

    headers = login(token)
    assert token not in client.get("/dashboard").text
    assert client.get("/projects").status_code == 401
    assert client.get("/projects", headers=headers).status_code == 200
    assert client.get("/humans", headers=headers).status_code == 401
    assert client.post("/dashboard/session", headers=headers).status_code == 401
    assert client.delete("/dashboard/session").status_code == 401
    assert client.delete("/dashboard/session", headers=headers).status_code == 204
    assert client.get("/projects", headers=headers).status_code == 401
    current = login(member)
    assert client.get("/projects", headers=headers).status_code == 401
    assert client.get("/projects", headers=current).status_code == 200
    core.revoke_token(core.authenticate(member)["token_id"], admin["id"])
    assert client.get("/projects", headers=current).status_code == 401
    current = login(token)
    monkeypatch.setattr("server.api.dashboard.monotonic", lambda: float("inf"))
    assert client.get("/projects", headers=current).status_code == 401


def test_synced_sqlite_checkout_is_available_only_for_read_only_tools(tmp_path, monkeypatch):
    monkeypatch.delenv("AGENTVCS_REPOSITORIES_ROOT", raising=False)
    monkeypatch.setenv("AGENTVCS_DATABASE_PATH", str(tmp_path / "data.db"))
    checkout = resolved_repositories_root(create=True) / "p_example"
    checkout.mkdir()
    assert analysis_checkout_path("p_example") == checkout
    with pytest.raises(RuntimeError):
        repository_checkout_path("p_example")
    with pytest.raises(ValueError):
        analysis_checkout_path("../outside")
