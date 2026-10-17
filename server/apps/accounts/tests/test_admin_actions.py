from __future__ import annotations

import pytest
from django.urls import reverse

from apps.accounts.models import AuthToken, ResetState, User
from apps.accounts.tokens import authenticate_token, issue_token

ADMIN_PASSWORD = "Admin-2026"


@pytest.fixture
def staff_client(client, db):
    staff = User.objects.create_superuser(phone="13900000000", password=ADMIN_PASSWORD)
    client.force_login(staff)
    return client


def _run_action(client, action: str, user: User):
    return client.post(
        reverse("admin:accounts_user_changelist"),
        {"action": action, "_selected_action": [str(user.pk)]},
        follow=True,
    )


@pytest.mark.django_db
def test_ban_action_disables_and_revokes(staff_client):
    user = User.objects.create_user(phone="13800000002", password="Workbench-2026")
    raw, _ = issue_token(user)

    response = _run_action(staff_client, "ban_users", user)
    assert response.status_code == 200

    user.refresh_from_db()
    assert user.is_active is False
    assert authenticate_token(raw) is None
    # 用户看得到的是「被停用」而不是「密码错」
    login = staff_client.post(
        "/api/v1/auth/login",
        {"phone": user.phone, "password": "Workbench-2026"},
        content_type="application/json",
    )
    assert login.status_code == 403
    assert "停用" in login.json()["detail"]


@pytest.mark.django_db
def test_unban_action_restores_login(staff_client):
    user = User.objects.create_user(
        phone="13800000003", password="Workbench-2026", is_active=False
    )
    _run_action(staff_client, "unban_users", user)
    user.refresh_from_db()
    assert user.is_active is True


@pytest.mark.django_db
def test_reset_password_action_uses_fixed_initial_password(staff_client):
    """重置后的密码是固定的 12345678，用户登录后在登录页自己改成新密码。"""

    user = User.objects.create_user(phone="13800000004", password="Workbench-2026")
    raw, _ = issue_token(user)

    _run_action(staff_client, "reset_password", user)

    user.refresh_from_db()
    assert not user.check_password("Workbench-2026")
    assert user.check_password("12345678")
    # 状态置成「已重置」，用户回登录页点「联系管理员」就能看到提示
    assert user.reset_state == ResetState.DONE
    # 旧凭证全部失效，用户必须用新密码重新登录
    assert authenticate_token(raw) is None
    assert AuthToken.objects.filter(user=user, revoked_at__isnull=True).count() == 0


@pytest.mark.django_db
def test_reset_password_action_does_not_print_the_password(staff_client):
    """固定密码不需要管理员抄给用户，后台消息里就不该出现它。"""

    user = User.objects.create_user(phone="13800000008", password="Workbench-2026")
    response = _run_action(staff_client, "reset_password", user)
    assert "12345678" not in response.content.decode()


@pytest.mark.django_db
def test_revoke_tokens_action(staff_client):
    user = User.objects.create_user(phone="13800000005", password="Workbench-2026")
    raw, _ = issue_token(user)
    _run_action(staff_client, "revoke_tokens", user)
    assert authenticate_token(raw) is None


@pytest.mark.django_db
def test_admin_can_see_cloud_data_scope(staff_client):
    """后台能列出用户：这是「管理员看所有用户」的最小验证。"""
    User.objects.create_user(phone="13800000006", password="Workbench-2026")
    response = staff_client.get(reverse("admin:accounts_user_changelist"))
    assert response.status_code == 200
    assert "13800000006" in response.content.decode()
