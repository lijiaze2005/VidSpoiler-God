"""账号额度：付费门先按额度模拟——没开额度就不能转写。

收费单位是账号（不是设备）：换号、换电脑都随意，但新账号默认没额度，
转写这条路就走不通，和本机有没有文件无关。
"""

from __future__ import annotations

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import QuotaMode, User
from apps.accounts.tokens import issue_token

QUOTA_URL = "/api/v1/auth/quota"
CHECK_URL = "/api/v1/auth/quota/check"
SPEND_URL = "/api/v1/auth/quota/spend"
ADMIN_PASSWORD = "Admin-2026"


def _client_for(user: User) -> APIClient:
    raw, _ = issue_token(user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    return client


def _user(phone: str, **extra: object) -> User:
    return User.objects.create_user(phone=phone, password="Workbench-2026", **extra)


@pytest.mark.django_db
def test_a_new_account_starts_without_quota():
    user = _user("13800000011")
    payload = _client_for(user).get(QUOTA_URL).json()
    assert payload["mode"] == QuotaMode.NONE
    assert payload["allowed"] is False
    assert payload["remaining_minutes"] == 0


@pytest.mark.django_db
def test_admin_accounts_are_never_blocked():
    """你自己得能一直用，不然升级完就被自己的门关在外面。"""

    admin = User.objects.create_superuser(phone="13900000001", password=ADMIN_PASSWORD)
    payload = _client_for(admin).get(QUOTA_URL).json()
    assert payload["allowed"] is True
    assert payload["mode"] == QuotaMode.UNLIMITED


@pytest.mark.django_db
def test_check_gives_a_reason_when_the_account_is_not_open():
    user = _user("13800000012")
    response = _client_for(user).post(CHECK_URL, {"estimated_seconds": 120}, format="json")
    assert response.status_code == 200
    payload = response.json()
    assert payload["allowed"] is False
    assert "开通" in payload["reason"] or "额度" in payload["reason"]


@pytest.mark.django_db
def test_unlimited_account_can_always_run():
    user = _user("13800000013", quota_mode=QuotaMode.UNLIMITED)
    payload = _client_for(user).post(
        CHECK_URL, {"estimated_seconds": 7200}, format="json"
    ).json()
    assert payload["allowed"] is True


@pytest.mark.django_db
def test_limited_account_needs_enough_minutes_left():
    user = _user("13800000014", quota_mode=QuotaMode.LIMITED, quota_minutes=30)
    client = _client_for(user)

    assert client.get(QUOTA_URL).json()["remaining_minutes"] == pytest.approx(30)
    short = client.post(CHECK_URL, {"estimated_seconds": 600}, format="json").json()
    assert short["allowed"] is True

    # 预计 40 分钟，剩 30 分钟：先拦住，别让他跑完才发现超了
    long = client.post(CHECK_URL, {"estimated_seconds": 2400}, format="json").json()
    assert long["allowed"] is False
    assert "额度" in long["reason"]


@pytest.mark.django_db
def test_spending_deducts_and_then_blocks():
    user = _user("13800000015", quota_mode=QuotaMode.LIMITED, quota_minutes=10)
    client = _client_for(user)

    spent = client.post(SPEND_URL, {"seconds": 300}, format="json").json()
    assert spent["used_minutes"] == pytest.approx(5)
    assert spent["remaining_minutes"] == pytest.approx(5)

    assert client.post(CHECK_URL, {"estimated_seconds": 60}, format="json").json()["allowed"] is True

    # 再用掉 5 分钟就见底：之后连 1 分钟都跑不了
    client.post(SPEND_URL, {"seconds": 300}, format="json")
    exhausted = client.post(CHECK_URL, {"estimated_seconds": 60}, format="json").json()
    assert exhausted["allowed"] is False
    assert client.get(QUOTA_URL).json()["remaining_minutes"] == pytest.approx(0)


@pytest.mark.django_db
def test_spending_never_goes_below_zero():
    user = _user("13800000016", quota_mode=QuotaMode.LIMITED, quota_minutes=10)
    client = _client_for(user)
    payload = client.post(SPEND_URL, {"seconds": 3600}, format="json").json()
    assert payload["remaining_minutes"] == pytest.approx(0)
    assert payload["used_minutes"] == pytest.approx(60)


@pytest.mark.django_db
def test_unlimited_account_spends_without_a_ceiling():
    user = _user("13800000017", quota_mode=QuotaMode.UNLIMITED)
    client = _client_for(user)
    client.post(SPEND_URL, {"seconds": 7200}, format="json")
    payload = client.get(QUOTA_URL).json()
    assert payload["allowed"] is True
    assert payload["used_minutes"] == pytest.approx(120)


@pytest.mark.django_db
def test_quota_endpoints_need_a_login():
    anonymous = APIClient()
    assert anonymous.get(QUOTA_URL).status_code == 401
    assert anonymous.post(CHECK_URL, {"estimated_seconds": 60}, format="json").status_code == 401
    assert anonymous.post(SPEND_URL, {"seconds": 60}, format="json").status_code == 401


@pytest.fixture
def staff_client(client, db):
    staff = User.objects.create_superuser(phone="13900000002", password=ADMIN_PASSWORD)
    client.force_login(staff)
    return client


def _run_user_action(client, action: str, user: User):
    return client.post(
        reverse("admin:accounts_user_changelist"),
        {"action": action, "_selected_action": [str(user.pk)]},
        follow=True,
    )


@pytest.mark.django_db
def test_admin_opens_quota_by_hand(staff_client):
    user = _user("13800000018")
    changelist = reverse("admin:accounts_user_changelist")

    # 后台能直接看到「谁开了、还剩多少」
    listed = staff_client.get(changelist)
    assert listed.status_code == 200

    _run_user_action(staff_client, "open_unlimited", user)
    user.refresh_from_db()
    assert user.quota_mode == QuotaMode.UNLIMITED
    assert user.remaining_minutes is None  # 无限就是没有上限

    _run_user_action(staff_client, "close_quota", user)
    user.refresh_from_db()
    assert user.quota_mode == QuotaMode.NONE


@pytest.mark.django_db
def test_admin_resets_used_minutes(staff_client):
    user = _user(
        "13800000019", quota_mode=QuotaMode.LIMITED, quota_minutes=60, used_minutes=45.5
    )
    _run_user_action(staff_client, "reset_usage", user)
    user.refresh_from_db()
    assert user.used_minutes == 0
    assert user.remaining_minutes == pytest.approx(60)
