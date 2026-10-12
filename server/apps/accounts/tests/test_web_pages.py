from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import User

PHONE = "13800000021"
GOOD_PASSWORD = "Workbench-2026"


def _register(client: Client, **overrides: str):
    payload = {
        "phone": PHONE,
        "nickname": "网页用户",
        "password": GOOD_PASSWORD,
        "password_confirm": GOOD_PASSWORD,
    }
    payload.update(overrides)
    return client.post(reverse("accounts:register"), payload)


@pytest.mark.django_db
def test_home_page_offers_register_and_login():
    response = Client().get(reverse("accounts:home"))
    assert response.status_code == 200
    body = response.content.decode()
    assert "注册新账号" in body and "登录" in body


@pytest.mark.django_db
def test_register_creates_user_and_signs_in():
    client = Client()
    response = _register(client)
    assert response.status_code == 302
    assert response.headers["Location"] == reverse("accounts:account")

    user = User.objects.get(phone=PHONE)
    assert user.check_password(GOOD_PASSWORD)
    # 注册后直接进入已登录状态
    assert client.get(reverse("accounts:account")).status_code == 200


@pytest.mark.django_db
def test_register_shows_errors_for_bad_input():
    client = Client()
    assert _register(client, phone="12345").status_code == 200
    assert "11 位大陆手机号" in client.post(
        reverse("accounts:register"),
        {
            "phone": "12345",
            "password": GOOD_PASSWORD,
            "password_confirm": GOOD_PASSWORD,
        },
    ).content.decode()

    mismatch = _register(client, password_confirm="Other-2026")
    assert "不一致" in mismatch.content.decode()


@pytest.mark.django_db
def test_register_rejects_duplicate_phone():
    User.objects.create_user(phone=PHONE, password=GOOD_PASSWORD)
    response = _register(Client())
    assert response.status_code == 200
    assert "已注册" in response.content.decode()


@pytest.mark.django_db
def test_login_page_flow():
    User.objects.create_user(phone=PHONE, password=GOOD_PASSWORD)
    client = Client()

    wrong = client.post(
        reverse("accounts:login"), {"phone": PHONE, "password": "Wrong-2026"}
    )
    assert wrong.status_code == 200
    assert "不正确" in wrong.content.decode()

    ok = client.post(
        reverse("accounts:login"), {"phone": PHONE, "password": GOOD_PASSWORD}
    )
    assert ok.status_code == 302
    account = client.get(reverse("accounts:account"))
    assert account.status_code == 200
    assert PHONE in account.content.decode()


@pytest.mark.django_db
def test_banned_user_sees_stopped_message():
    user = User.objects.create_user(phone=PHONE, password=GOOD_PASSWORD)
    user.is_active = False
    user.save(update_fields=["is_active"])
    response = Client().post(
        reverse("accounts:login"), {"phone": PHONE, "password": GOOD_PASSWORD}
    )
    assert "停用" in response.content.decode()


@pytest.mark.django_db
def test_account_page_requires_login():
    response = Client().get(reverse("accounts:account"))
    assert response.status_code == 302
    assert "/login/" in response.headers["Location"]


@pytest.mark.django_db
def test_logout_clears_session():
    client = Client()
    _register(client)
    out = client.post(reverse("accounts:logout"))
    assert out.status_code == 302
    # 退出后再打开账号页会被要求登录
    assert client.get(reverse("accounts:account")).status_code == 302
