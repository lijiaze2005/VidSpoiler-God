import json

import httpx
import pytest

from app.infrastructure.supabase_api import (
    SupabaseClient,
    SupabaseError,
    jwt_subject,
    synthetic_email,
)


def test_synthetic_email_is_stable_and_email_safe():
    first = synthetic_email("138 0013 8000")
    second = synthetic_email("138-0013-8000")

    assert first == second
    assert first.endswith("@vtw.local")
    assert first.isascii()
    assert all(char not in first for char in " +%")


def test_sign_in_normalizes_supabase_session():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/auth/v1/token"
        assert request.url.params["grant_type"] == "password"
        body = json.loads(request.content)
        assert body["email"] == synthetic_email("13800138000")
        return httpx.Response(
            200,
            json={
                "access_token": "access-token",
                "refresh_token": "refresh-token",
                "expires_at": 1_800_000_000,
                "user": {
                    "id": "user-123",
                    "email": synthetic_email("13800138000"),
                    "user_metadata": {"phone": "13800138000", "nickname": "小李"},
                },
            },
        )

    client = SupabaseClient(
        "https://demo.supabase.co",
        "anon-key",
        transport=httpx.MockTransport(handler),
    )
    session = client.sign_in("138 0013 8000", "Workbench-2026")

    assert session["token"] == "access-token"
    assert session["refresh_token"] == "refresh-token"
    assert session["user_id"] == "user-123"
    assert session["user"]["phone"] == "13800138000"
    assert session["user"]["nickname"] == "小李"
    assert session["expires_at"].endswith("Z")


def test_signup_without_session_explains_email_confirmation_setting():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"user": {"id": "user-123"}})

    client = SupabaseClient(
        "https://demo.supabase.co",
        "anon-key",
        transport=httpx.MockTransport(handler),
    )

    with pytest.raises(SupabaseError) as caught:
        client.sign_up("13800138000", "Workbench-2026", "小李")

    assert caught.value.code == "CONFIRM_EMAIL"
    assert "关闭" in str(caught.value)


def test_jwt_subject_reads_the_user_id_without_network():
    token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJ1c2VyLTEyMyJ9.signature"
    assert jwt_subject(token) == "user-123"
    assert jwt_subject("not-a-jwt") is None
