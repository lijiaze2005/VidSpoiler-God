from __future__ import annotations

from datetime import timedelta

import pytest
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import AuthToken, User
from apps.accounts.tokens import authenticate_token, issue_token

GOOD_PASSWORD = "Workbench-2026"
PHONE = "13800000001"


def register(client: APIClient, phone: str = PHONE, password: str = GOOD_PASSWORD):
    return client.post(
        "/api/v1/auth/register",
        {
            "phone": phone,
            "password": password,
            "password_confirm": password,
            "nickname": "小李",
        },
        format="json",
    )


def login(client: APIClient, phone: str = PHONE, password: str = GOOD_PASSWORD):
    return client.post(
        "/api/v1/auth/login", {"phone": phone, "password": password}, format="json"
    )


@pytest.mark.django_db
def test_health_needs_no_token():
    response = APIClient().get("/api/v1/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.django_db
def test_register_creates_user_and_token():
    client = APIClient()
    response = register(client)
    assert response.status_code == 201
    payload = response.json()
    assert payload["token"]
    assert payload["user"]["phone"] == PHONE

    user = User.objects.get(phone=PHONE)
    assert user.nickname == "小李"
    # 密码只存哈希
    assert user.password != GOOD_PASSWORD
    assert user.check_password(GOOD_PASSWORD)
    assert authenticate_token(payload["token"]) is not None


@pytest.mark.django_db
def test_register_rejects_bad_input():
    client = APIClient()
    assert register(client, phone="12345").status_code == 400
    assert register(client, password="12345678").status_code == 400  # 纯数字被拒

    mismatch = client.post(
        "/api/v1/auth/register",
        {"phone": PHONE, "password": GOOD_PASSWORD, "password_confirm": "Other-2026"},
        format="json",
    )
    assert mismatch.status_code == 400
    assert "不一致" in mismatch.json()["detail"]

    assert register(client).status_code == 201
    duplicate = register(client)
    assert duplicate.status_code == 400
    assert "已注册" in duplicate.json()["detail"]


@pytest.mark.django_db
def test_register_normalizes_phone_with_spaces():
    client = APIClient()
    response = register(client, phone="138 0000-0001")
    assert response.status_code == 201
    assert User.objects.filter(phone=PHONE).exists()


@pytest.mark.django_db
def test_login_success_and_failure():
    register(APIClient())
    client = APIClient()
    assert login(client).status_code == 200

    wrong = client.post(
        "/api/v1/auth/login", {"phone": PHONE, "password": "Wrong-2026"}, format="json"
    )
    assert wrong.status_code == 401
    assert "不正确" in wrong.json()["detail"]


@pytest.mark.django_db
def test_login_reports_banned_account():
    register(APIClient())
    user = User.objects.get(phone=PHONE)
    user.is_active = False
    user.save(update_fields=["is_active"])
    response = login(APIClient())
    assert response.status_code == 403
    assert "停用" in response.json()["detail"]


@pytest.mark.django_db
def test_me_requires_valid_token():
    register(APIClient())
    token = login(APIClient()).json()["token"]
    client = APIClient()

    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/auth/me", HTTP_AUTHORIZATION="Bearer nope").status_code == 401
    assert client.get("/api/v1/auth/me", HTTP_AUTHORIZATION="Token abc").status_code == 401

    ok = client.get("/api/v1/auth/me", HTTP_AUTHORIZATION=f"Bearer {token}")
    assert ok.status_code == 200
    assert ok.json()["user"]["phone"] == PHONE
    assert ok.json()["expires_at"] is not None


@pytest.mark.django_db
def test_expired_and_revoked_tokens_are_rejected():
    register(APIClient())
    user = User.objects.get(phone=PHONE)

    expired_raw, expired = issue_token(user, ttl_days=1)
    AuthToken.objects.filter(pk=expired.pk).update(
        expires_at=timezone.now() - timedelta(minutes=1)
    )
    assert authenticate_token(expired_raw) is None

    revoked_raw, revoked = issue_token(user)
    AuthToken.objects.filter(pk=revoked.pk).update(revoked_at=timezone.now())
    assert authenticate_token(revoked_raw) is None


@pytest.mark.django_db
def test_logout_revokes_only_current_token():
    register(APIClient())
    first = login(APIClient()).json()["token"]
    second = login(APIClient()).json()["token"]
    client = APIClient()

    out = client.post("/api/v1/auth/logout", HTTP_AUTHORIZATION=f"Bearer {first}")
    assert out.status_code == 204
    assert authenticate_token(first) is None
    assert authenticate_token(second) is not None


@pytest.mark.django_db
def test_password_change_revokes_other_devices():
    register(APIClient())
    other = login(APIClient()).json()["token"]
    current = login(APIClient()).json()["token"]
    client = APIClient()

    wrong = client.post(
        "/api/v1/auth/password",
        {"old_password": "Nope-2026", "new_password": "Workbench-2027", "new_password_confirm": "Workbench-2027"},
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {current}",
    )
    assert wrong.status_code == 400

    ok = client.post(
        "/api/v1/auth/password",
        {
            "old_password": GOOD_PASSWORD,
            "new_password": "Workbench-2027",
            "new_password_confirm": "Workbench-2027",
        },
        format="json",
        HTTP_AUTHORIZATION=f"Bearer {current}",
    )
    assert ok.status_code == 200
    assert authenticate_token(other) is None  # 别的设备被踢下线
    assert authenticate_token(current) is not None  # 当前这台还能用

    user = User.objects.get(phone=PHONE)
    assert user.check_password("Workbench-2027")


@pytest.mark.django_db
@override_settings(TOKEN_MAX_PER_USER=3)
def test_old_tokens_are_trimmed_when_too_many():
    register(APIClient())
    user = User.objects.get(phone=PHONE)
    raws = [issue_token(user)[0] for _ in range(5)]
    active = AuthToken.objects.filter(user=user, revoked_at__isnull=True).count()
    assert active == 3
    # 最早签发的两张已被吊销
    assert authenticate_token(raws[0]) is None
    assert authenticate_token(raws[-1]) is not None

