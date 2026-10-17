import json

import httpx
import pytest

from apps.cloud.supabase_admin import SupabaseAdminClient, SupabaseAdminError


def test_ban_and_reset_password_call_the_admin_api():
    seen: list[tuple[str, str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(
            (request.method, request.url.path, json.loads(request.content or b"{}"))
        )
        return httpx.Response(200, json={"id": "user-1"})

    client = SupabaseAdminClient(
        "https://demo.supabase.co",
        "service-role-key",
        transport=httpx.MockTransport(handler),
    )
    client.ban_user("user-1")
    client.reset_password("user-1", "12345678")

    assert seen[0] == (
        "PUT",
        "/auth/v1/admin/users/user-1",
        {"ban_duration": "876000h"},
    )
    assert seen[1] == (
        "PUT",
        "/auth/v1/admin/users/user-1",
        {"password": "12345678"},
    )


def test_unban_uses_none_duration():
    def handler(request: httpx.Request) -> httpx.Response:
        assert json.loads(request.content) == {"ban_duration": "none"}
        return httpx.Response(200, json={"id": "user-1"})

    client = SupabaseAdminClient(
        "https://demo.supabase.co",
        "service-role-key",
        transport=httpx.MockTransport(handler),
    )
    client.unban_user("user-1")


def test_sign_out_tolerates_an_old_api_without_logout_endpoint():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"message": "not found"})

    client = SupabaseAdminClient(
        "https://demo.supabase.co",
        "service-role-key",
        transport=httpx.MockTransport(handler),
    )
    client.sign_out_user("user-1")


def test_missing_service_key_is_a_clear_error(monkeypatch):
    from django.conf import settings

    monkeypatch.setattr(settings, "SUPABASE_URL", "")
    monkeypatch.setattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "")

    with pytest.raises(SupabaseAdminError) as caught:
        SupabaseAdminClient.from_settings()

    assert "VTW_SUPABASE_SERVICE_ROLE_KEY" in str(caught.value)
