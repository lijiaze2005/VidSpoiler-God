"""总结 Key 的校验：不再要求「长得像 DeepSeek 官方 Key」。

只有官方 DeepSeek 地址才做格式预检（省一次没必要的请求），
换成中转站或别家服务商时，一律以接口的真实回应为准。
"""

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import settings as app_settings
from app.infrastructure import deepseek as deepseek_module
from app.infrastructure.database import init_database
from app.infrastructure.deepseek import ApiKeyProbe, probe_api_key
from app.main import app

client = TestClient(app)

RESET = {
    "summary_provider": "",
    "summary_base_url": "",
    "summary_model": "",
    "deepseek_api_key": "",
}

# 官方格式：sk- 加 32 位十六进制
OFFICIAL_KEY = "sk-" + "a1" * 16


@pytest.fixture(autouse=True)
def _clean_summary_settings():
    init_database()
    client.patch("/api/settings", json=RESET)
    yield
    client.patch("/api/settings", json=RESET)


def _stub_probe(monkeypatch, *, ok: bool, message: str, models: tuple[str, ...] = ()) -> list[dict]:
    """把真实网络调用换成桩，并记下调用参数。"""

    calls: list[dict] = []

    def fake_probe(api_key, *, base_url, timeout=15.0, transport=None):
        calls.append({"api_key": api_key, "base_url": base_url})
        return ApiKeyProbe(ok, message, models)

    monkeypatch.setattr(deepseek_module, "probe_api_key", fake_probe)
    return calls


def test_gateway_key_is_probed_against_the_configured_endpoint(monkeypatch):
    calls = _stub_probe(monkeypatch, ok=True, message="Key 有效", models=("gpt-4o-mini",))
    client.patch(
        "/api/settings",
        json={"summary_provider": "custom", "summary_base_url": "https://gateway.example.com/v1"},
    )

    saved = client.patch("/api/settings", json={"deepseek_api_key": "gw-abc123"}).json()

    check = saved["summary_key_check"]
    assert check["ok"] is True
    assert check["models"] == ["gpt-4o-mini"]
    assert calls == [{"api_key": "gw-abc123", "base_url": "https://gateway.example.com/v1"}]


def test_short_official_deepseek_key_is_rejected_before_any_request(monkeypatch):
    calls = _stub_probe(monkeypatch, ok=True, message="不该走到这里")

    saved = client.patch("/api/settings", json={"deepseek_api_key": "sk-not-a-real-key"}).json()

    check = saved["summary_key_check"]
    assert check["ok"] is False
    assert "格式" in check["message"]
    assert calls == []


def test_official_shape_key_is_probed(monkeypatch):
    calls = _stub_probe(monkeypatch, ok=True, message="Key 有效")
    saved = client.patch("/api/settings", json={"deepseek_api_key": OFFICIAL_KEY}).json()
    assert saved["summary_key_check"]["ok"] is True
    assert calls == [{"api_key": OFFICIAL_KEY, "base_url": "https://api.deepseek.com"}]


def test_same_alien_key_is_accepted_once_the_provider_is_not_deepseek(monkeypatch):
    """同一个 Key：官方地址下被格式预检挡住，换到中转站就能用。"""

    _stub_probe(monkeypatch, ok=True, message="Key 有效")
    client.patch(
        "/api/settings",
        json={"summary_provider": "custom", "summary_base_url": "https://gateway.example.com/v1"},
    )
    saved = client.patch("/api/settings", json={"deepseek_api_key": "sk-not-a-real-key"}).json()
    assert saved["summary_key_check"]["ok"] is True


def test_verify_endpoint_returns_the_model_list(monkeypatch):
    _stub_probe(monkeypatch, ok=True, message="Key 有效", models=("a", "b"))
    client.patch("/api/settings", json={"deepseek_api_key": OFFICIAL_KEY})

    payload = client.post("/api/settings/verify-summary").json()

    assert payload["ok"] is True
    assert payload["models"] == ["a", "b"]


def test_verify_asks_for_an_address_when_the_gateway_has_none(monkeypatch):
    """选了自定义服务商但没有地址：别拿这个 Key 去打 DeepSeek 官方接口。"""

    calls = _stub_probe(monkeypatch, ok=True, message="不该走到这里")
    client.patch("/api/settings", json={"summary_provider": "custom", "summary_base_url": ""})

    saved = client.patch("/api/settings", json={"deepseek_api_key": "gw-abc123"}).json()

    check = saved["summary_key_check"]
    assert check["ok"] is False
    assert "接口地址" in check["message"]
    assert calls == []


def test_verify_endpoint_without_a_key_says_so(monkeypatch):
    # 用例环境默认给了一个假 Key（见 conftest），这里要造「一个都没配」的状态
    monkeypatch.setattr(app_settings, "deepseek_api_key", "")
    payload = client.post("/api/settings/verify-summary").json()
    assert payload["ok"] is False
    assert "还没有配置" in payload["message"]


def _transport(models_status: int, models_body=None, balance_status: int = 404, balance_body=None):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            if models_body is None:
                return httpx.Response(models_status)
            return httpx.Response(models_status, json=models_body)
        if balance_body is None:
            return httpx.Response(balance_status)
        return httpx.Response(balance_status, json=balance_body)

    return httpx.MockTransport(handler)


def test_probe_returns_models_without_duplicates():
    result = probe_api_key(
        "gw-1",
        base_url="https://gw.example.com/v1",
        transport=_transport(200, {"data": [{"id": "b"}, {"id": "a"}, {"id": "a"}]}),
    )
    assert result.ok is True
    assert result.models == ("b", "a")


def test_probe_reports_balance_when_available():
    result = probe_api_key(
        OFFICIAL_KEY,
        base_url="https://api.deepseek.com",
        transport=_transport(
            200,
            {"data": [{"id": "deepseek-chat"}]},
            balance_status=200,
            balance_body={"balance_infos": [{"total_balance": "12.34", "currency": "CNY"}]},
        ),
    )
    assert result.ok is True
    assert "12.34" in result.message
    assert result.models == ("deepseek-chat",)


def test_probe_treats_401_as_invalid_key():
    result = probe_api_key(
        "nope", base_url="https://gw.example.com/v1", transport=_transport(401, balance_status=401)
    )
    assert result.ok is False
    assert "401" in result.message


def test_probe_falls_back_when_models_endpoint_is_missing():
    """有些网关不实现 GET /models，这时用余额接口确认鉴权就行。"""

    result = probe_api_key(
        OFFICIAL_KEY,
        base_url="https://api.deepseek.com",
        transport=_transport(
            404,
            balance_status=200,
            balance_body={"balance_infos": [{"total_balance": "5.00", "currency": "USD"}]},
        ),
    )
    assert result.ok is True
    assert result.models == ()


def test_probe_says_it_cannot_tell_when_both_endpoints_are_missing():
    result = probe_api_key(
        OFFICIAL_KEY, base_url="https://api.deepseek.com", transport=_transport(404)
    )
    assert result.ok is False
    assert "无法确认" in result.message


def test_probe_rejects_an_empty_key():
    result = probe_api_key("  ", base_url="https://api.deepseek.com")
    assert result.ok is False
    assert result.models == ()
