from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import account as account_module
from app.config import settings
from app.infrastructure.account_api import AccountApiError
from app.infrastructure.account_store import clear_session, read_session, read_token
from app.main import app

client = TestClient(app)

SESSION_PAYLOAD = {
    "token": "server-token-abc",
    "expires_at": "2026-11-11T00:00:00Z",
    "user": {"phone": "13800000031", "nickname": "小李"},
}


@pytest.fixture(autouse=True)
def clean_session():
    clear_session()
    yield
    clear_session()


def test_status_without_session(monkeypatch):
    monkeypatch.setattr(account_module.account_api, "health", lambda: True)
    payload = client.get("/api/account").json()
    assert payload["logged_in"] is False
    assert payload["server_base_url"] == settings.server_base_url
    assert payload["server_reachable"] is True


def test_login_saves_encrypted_session(monkeypatch):
    monkeypatch.setattr(account_module.account_api, "health", lambda: True)
    monkeypatch.setattr(
        account_module.account_api, "login", lambda **_kwargs: dict(SESSION_PAYLOAD)
    )
    monkeypatch.setattr(
        account_module.account_api, "me", lambda _token: {"user": {"phone": "13800000031"}}
    )

    response = client.post(
        "/api/account/login",
        json={"phone": "13800000031", "password": "Workbench-2026"},
    )
    assert response.status_code == 200
    assert response.json()["logged_in"] is True

    # 落盘的是加密后的 token，明文不出现在文件里
    session_file = settings.data_dir / "session.json"
    stored_text = session_file.read_text(encoding="utf-8")
    assert "server-token-abc" not in stored_text
    assert read_token() == "server-token-abc"
    assert read_session()["phone"] == "13800000031"

    status = client.get("/api/account").json()
    assert status["logged_in"] is True
    assert status["phone"] == "13800000031"


def test_login_surfaces_server_message(monkeypatch):
    def fake_login(**_kwargs):
        raise AccountApiError("SERVER_ERROR", "手机号或密码不正确")

    monkeypatch.setattr(account_module.account_api, "login", fake_login)
    response = client.post(
        "/api/account/login", json={"phone": "13800000031", "password": "nope-1234"}
    )
    assert response.status_code == 400
    assert "不正确" in response.json()["detail"]


def test_login_reports_unreachable_server(monkeypatch):
    def fake_login(**_kwargs):
        raise AccountApiError("SERVER_UNREACHABLE", "连不上账号服务端")

    monkeypatch.setattr(account_module.account_api, "login", fake_login)
    response = client.post(
        "/api/account/login", json={"phone": "13800000031", "password": "nope-1234"}
    )
    assert response.status_code == 503
    assert "连不上" in response.json()["detail"]


def test_status_clears_session_when_server_rejects_token(monkeypatch):
    monkeypatch.setattr(account_module.account_api, "health", lambda: True)
    monkeypatch.setattr(
        account_module.account_api, "login", lambda **_kwargs: dict(SESSION_PAYLOAD)
    )
    client.post(
        "/api/account/login",
        json={"phone": "13800000031", "password": "Workbench-2026"},
    )

    def fake_me(_token):
        raise AccountApiError("UNAUTHORIZED", "登录已过期或被停用，请重新登录")

    monkeypatch.setattr(account_module.account_api, "me", fake_me)
    payload = client.get("/api/account").json()
    assert payload["logged_in"] is False
    assert read_token() is None


def test_logout_clears_local_session(monkeypatch):
    monkeypatch.setattr(
        account_module.account_api, "login", lambda **_kwargs: dict(SESSION_PAYLOAD)
    )
    client.post(
        "/api/account/login",
        json={"phone": "13800000031", "password": "Workbench-2026"},
    )
    monkeypatch.setattr(account_module.account_api, "logout", lambda _token: None)
    assert client.post("/api/account/logout").json()["logged_in"] is False
    assert read_token() is None


def test_balance_is_explicitly_not_ready():
    payload = client.get("/api/account/balance").json()
    assert payload["balance_seconds"] is None
    assert "计费" in payload["note"]


def test_admin_proxy_forwards_to_server(monkeypatch):
    seen: dict[str, str] = {}

    async def fake_request(method, url, *, body, headers):
        seen["method"] = method
        seen["url"] = url
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8", "set-cookie": "sessionid=abc; Path=/"},
            content=b"<html>Django admin</html>",
        )

    monkeypatch.setattr(account_module, "_upstream_request", fake_request)
    response = client.get("/admin/login/?next=/admin/")
    assert response.status_code == 200
    assert "Django admin" in response.text
    assert seen["url"].startswith(settings.server_base_url.rstrip("/") + "/admin/login/")
    assert "next=" in seen["url"]
    assert "sessionid=abc" in response.headers["set-cookie"]


def test_admin_proxy_reports_unreachable_server(monkeypatch):
    async def fake_request(method, url, *, body, headers):
        raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(account_module, "_upstream_request", fake_request)
    response = client.get("/admin/")
    assert response.status_code == 503
    assert "连不上账号服务端" in response.json()["detail"]
