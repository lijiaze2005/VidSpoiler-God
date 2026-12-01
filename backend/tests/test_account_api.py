from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.api import account as account_module
from app.config import settings
from app.infrastructure.account_api import AccountApiError
from app.infrastructure.account_store import (
    clear_session,
    read_refresh_token,
    read_session,
    read_token,
    read_user_id,
)
from app.infrastructure.supabase_api import SupabaseError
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
    assert payload["server_base_url"] == settings.supabase_url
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


def test_login_saves_refresh_token_and_user_id_encrypted(monkeypatch):
    payload = {
        **SESSION_PAYLOAD,
        "refresh_token": "refresh-token-abc",
        "user_id": "user-123",
    }
    monkeypatch.setattr(
        account_module.account_api, "login", lambda **_kwargs: dict(payload)
    )
    client.post(
        "/api/account/login",
        json={"phone": "13800000031", "password": "Workbench-2026"},
    )

    stored_text = (settings.data_dir / "session.json").read_text(encoding="utf-8")
    assert "refresh-token-abc" not in stored_text
    assert read_refresh_token() == "refresh-token-abc"
    assert read_user_id() == "user-123"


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


def test_registration_network_failure_uses_non_technical_message(monkeypatch):
    class UnreachableClient:
        def sign_up(self, *_args, **_kwargs):
            raise SupabaseError("UNREACHABLE", "连接超时")

    monkeypatch.setattr(
        account_module.account_api, "client_from_settings", UnreachableClient
    )

    with pytest.raises(AccountApiError) as caught:
        account_module.account_api.register(
            phone="13800000031",
            password="Workbench-2026",
            password_confirm="Workbench-2026",
            nickname="",
        )

    assert str(caught.value) == "账号服务暂时不可用，请检查网络后重试"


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


def test_password_reset_request_forwards_state(monkeypatch):
    monkeypatch.setattr(
        account_module.account_api,
        "request_password_reset",
        lambda _phone: {"state": "done", "detail": "已重置密码：管理员已把你的密码重置为初始密码"},
    )
    response = client.post(
        "/api/account/password/reset-request", json={"phone": "13800000031"}
    )
    assert response.status_code == 200
    assert response.json()["state"] == "done"


def test_password_reset_request_surfaces_server_message(monkeypatch):
    def fake_request(_phone):
        raise AccountApiError("SERVER_ERROR", "请输入 11 位大陆手机号")

    monkeypatch.setattr(account_module.account_api, "request_password_reset", fake_request)
    response = client.post(
        "/api/account/password/reset-request", json={"phone": "12345"}
    )
    assert response.status_code == 400
    assert "11 位" in response.json()["detail"]


def test_change_password_with_old_password(monkeypatch):
    captured = {}

    def fake_change(**kwargs):
        captured.update(kwargs)
        return {"detail": "密码已更新，请用新密码登录"}

    monkeypatch.setattr(account_module.account_api, "change_password", fake_change)
    response = client.post(
        "/api/account/password/change",
        json={
            "phone": "13800000031",
            "old_password": "12345678",
            "new_password": "Workbench-2027",
            "new_password_confirm": "Workbench-2027",
        },
    )
    assert response.status_code == 200
    assert response.json()["detail"] == "密码已更新，请用新密码登录"
    assert captured == {
        "phone": "13800000031",
        "old_password": "12345678",
        "new_password": "Workbench-2027",
        "new_password_confirm": "Workbench-2027",
    }
    # 改密码不该顺手把本机登录态写进去
    assert read_token() is None


def test_change_password_surfaces_wrong_old_password(monkeypatch):
    def fake_change(**_kwargs):
        raise AccountApiError("SERVER_ERROR", "手机号或原密码不正确")

    monkeypatch.setattr(account_module.account_api, "change_password", fake_change)
    response = client.post(
        "/api/account/password/change",
        json={
            "phone": "13800000031",
            "old_password": "nope-1234",
            "new_password": "Workbench-2027",
            "new_password_confirm": "Workbench-2027",
        },
    )
    assert response.status_code == 400
    assert "不正确" in response.json()["detail"]


def test_the_user_app_has_no_admin_entry():
    """用户端不再转发后台：管理后台是另一个应用，直连账号服务端。"""

    assert client.get("/admin/").status_code == 404
    assert client.get("/static/admin/css/base.css").status_code == 404
