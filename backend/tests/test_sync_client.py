import json

import httpx

from app.infrastructure import sync_client
from app.infrastructure.supabase_api import SupabaseClient


def test_push_calls_the_supabase_sync_rpc(monkeypatch):
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={"accepted": {"documents": 1}, "skipped": [], "server_time": "now"},
        )

    monkeypatch.setattr(
        sync_client,
        "client_from_settings",
        lambda: SupabaseClient(
            "https://demo.supabase.co",
            "anon-key",
            transport=httpx.MockTransport(handler),
        ),
    )

    payload = {"documents": [{"remote_key": "d1"}], "summaries": [], "deletions": []}
    result = sync_client.push(payload, token="access-token")

    assert result["accepted"]["documents"] == 1
    assert seen[0].method == "POST"
    assert seen[0].url.path == "/rest/v1/rpc/sync_push"
    assert seen[0].headers["apikey"] == "anon-key"
    assert seen[0].headers["authorization"] == "Bearer access-token"
    assert json.loads(seen[0].content) == payload
