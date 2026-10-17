"""登录页自助改密码 + 管理员重置这条链路的接口测试。

完整链路：用户在登录页点「联系管理员重置密码」提交申请（状态 requested）→
管理员在后台重置成固定初始密码（状态 done）→ 用户回来看到「已重置密码」→
用初始密码在登录页自助改成自己的新密码（状态清回 none）。
"""

from __future__ import annotations

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import ResetState, User
from apps.accounts.tokens import authenticate_token, issue_token

PHONE = "13800000011"
OLD_PASSWORD = "Workbench-2026"
NEW_PASSWORD = "Workbench-2027"
# 管理员重置后发给用户的固定初始密码
RESET_PASSWORD = "12345678"

RESET_REQUEST = "/api/v1/auth/password/reset-request"
PASSWORD_CHANGE = "/api/v1/auth/password/change"


def _user(phone: str = PHONE, password: str = OLD_PASSWORD, **extra: object) -> User:
    return User.objects.create_user(phone=phone, password=password, nickname="小李", **extra)


def _request_reset(client: APIClient, phone: str = PHONE):  # type: ignore[no-untyped-def]
    return client.post(RESET_REQUEST, {"phone": phone}, format="json")


def _change_password(  # type: ignore[no-untyped-def]
    client: APIClient,
    *,
    phone: str = PHONE,
    old_password: str = OLD_PASSWORD,
    new_password: str = NEW_PASSWORD,
    new_password_confirm: str | None = None,
):
    return client.post(
        PASSWORD_CHANGE,
        {
            "phone": phone,
            "old_password": old_password,
            "new_password": new_password,
            "new_password_confirm": new_password_confirm or new_password,
        },
        format="json",
    )


def _admin_reset(user: User) -> None:
    """管理员在后台点完「重置密码」后，账号应该是的样子。"""

    user.set_password(RESET_PASSWORD)
    user.reset_state = ResetState.DONE
    user.reset_requested_at = timezone.now()
    user.save(update_fields=["password", "reset_state", "reset_requested_at"])


@pytest.mark.django_db
def test_reset_request_records_waiting_state():
    user = _user()
    response = _request_reset(APIClient())
    assert response.status_code == 200
    assert response.json()["state"] == "requested"

    user.refresh_from_db()
    assert user.reset_state == ResetState.REQUESTED
    assert user.reset_requested_at is not None


@pytest.mark.django_db
def test_reset_request_is_idempotent_while_waiting():
    """反复点不改变状态、也不刷新申请时间，管理员看到的排队顺序才稳定。"""

    user = _user()
    assert _request_reset(APIClient()).json()["state"] == "requested"
    user.refresh_from_db()
    requested_at = user.reset_requested_at

    assert _request_reset(APIClient()).json()["state"] == "requested"
    user.refresh_from_db()
    assert user.reset_requested_at == requested_at


@pytest.mark.django_db
def test_reset_request_reports_done_after_admin_reset():
    """管理员重置过之后，用户再点「联系管理员」看到的就是「已重置密码」。"""

    user = _user()
    _admin_reset(user)

    payload = _request_reset(APIClient()).json()
    assert payload["state"] == "done"
    assert "已重置" in payload["detail"]


@pytest.mark.django_db
def test_reset_request_reports_unknown_phone():
    response = _request_reset(APIClient(), phone="13800000099")
    assert response.status_code == 200
    assert response.json()["state"] == "unknown"


@pytest.mark.django_db
def test_reset_request_rejects_malformed_phone():
    assert _request_reset(APIClient(), phone="12345").status_code == 400


@pytest.mark.django_db
def test_reset_request_does_not_ask_for_the_password():
    """申请重置只需要手机号：带密码字段也不该被当成登录用。"""

    user = _user()
    response = APIClient().post(
        RESET_REQUEST, {"phone": PHONE, "password": OLD_PASSWORD}, format="json"
    )
    assert response.status_code == 200
    user.refresh_from_db()
    assert user.check_password(OLD_PASSWORD)


@pytest.mark.django_db
def test_change_password_with_old_password():
    user = _user()
    response = _change_password(APIClient())
    assert response.status_code == 200

    user.refresh_from_db()
    assert user.check_password(NEW_PASSWORD)
    assert not user.check_password(OLD_PASSWORD)
    assert user.reset_state == ResetState.NONE
    assert user.reset_requested_at is None


@pytest.mark.django_db
def test_change_password_logs_out_other_devices():
    user = _user()
    raw, _ = issue_token(user)

    assert _change_password(APIClient()).status_code == 200
    assert authenticate_token(raw) is None


@pytest.mark.django_db
def test_change_password_rejects_wrong_old_password():
    user = _user()
    response = _change_password(APIClient(), old_password="Nope-2026")
    assert response.status_code == 400
    assert "不正确" in response.json()["detail"]

    user.refresh_from_db()
    assert user.check_password(OLD_PASSWORD)


@pytest.mark.django_db
def test_change_password_does_not_reveal_unknown_phone():
    """没注册过的号码和密码错报同一句话，和登录接口一个口径。"""

    unknown = _change_password(APIClient(), phone="13800000099", old_password="Nope-2026")
    wrong_password = _change_password(APIClient(), old_password="Nope-2026")
    assert unknown.status_code == wrong_password.status_code == 400
    assert unknown.json()["detail"] == wrong_password.json()["detail"]


@pytest.mark.django_db
def test_change_password_rejects_disabled_account():
    _user(is_active=False)
    response = _change_password(APIClient())
    assert response.status_code == 403
    assert "停用" in response.json()["detail"]


@pytest.mark.django_db
def test_change_password_rejects_mismatched_confirmation():
    user = _user()
    response = _change_password(APIClient(), new_password_confirm="Other-2027")
    assert response.status_code == 400

    user.refresh_from_db()
    assert user.check_password(OLD_PASSWORD)


@pytest.mark.django_db
def test_change_password_accepts_the_temporary_password():
    """管理员重置成固定初始密码后，用户能拿它换掉，换完状态就清了。"""

    user = _user()
    _admin_reset(user)

    response = _change_password(APIClient(), old_password=RESET_PASSWORD)
    assert response.status_code == 200

    user.refresh_from_db()
    assert user.check_password(NEW_PASSWORD)
    assert user.reset_state == ResetState.NONE


@pytest.mark.django_db
def test_change_password_rejects_keeping_the_temporary_password():
    """固定初始密码是弱密码，改密码时不能原样再设一遍。"""

    user = _user()
    _admin_reset(user)

    response = _change_password(
        APIClient(), old_password=RESET_PASSWORD, new_password=RESET_PASSWORD
    )
    assert response.status_code == 400

    user.refresh_from_db()
    assert user.check_password(RESET_PASSWORD)
