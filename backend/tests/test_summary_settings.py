"""AI 总结的服务商设置：用户选服务商，接口地址与模型跟着预设走。

环境变量（VTW_DEEPSEEK_BASE_URL / VTW_DEEPSEEK_MODEL）继续作为默认服务商的兜底，
网关部署时改 .env.local 仍然有效；用户在界面上手填的值优先。
"""

import pytest
from fastapi.testclient import TestClient

from app.config import settings as app_settings
from app.infrastructure.database import init_database
from app.main import app

client = TestClient(app)

# 三个字段传空串表示「清除自定义，回到预设 / 环境变量」
RESET = {
    "summary_provider": "",
    "summary_base_url": "",
    "summary_model": "",
    "deepseek_api_key": "",
}


@pytest.fixture(autouse=True)
def _clean_summary_settings():
    """设置落在共享的测试库里，跑完要还原，别把 Key 状态留给其它用例。"""

    init_database()
    client.patch("/api/settings", json=RESET)
    yield
    client.patch("/api/settings", json=RESET)


def _settings() -> dict[str, object]:
    return client.get("/api/settings").json()


def test_defaults_to_deepseek_with_env_endpoint():
    payload = _settings()
    assert payload["summary_provider"] == "deepseek"
    assert payload["summary_base_url"] == "https://api.deepseek.com"
    assert payload["summary_model"] == "deepseek-chat"
    assert payload["summary_base_url_custom"] is False
    assert payload["summary_model_custom"] is False


def test_switching_provider_swaps_the_default_endpoint():
    client.patch("/api/settings", json={"summary_provider": "openai"})
    payload = _settings()
    assert payload["summary_base_url"] == "https://api.openai.com/v1"
    assert payload["summary_model"] == "gpt-4o-mini"
    # 没手填就不算自定义：以后预设改了、或环境变量变了，用户还跟着走
    assert payload["summary_base_url_custom"] is False


def test_hand_written_endpoint_overrides_the_preset():
    client.patch(
        "/api/settings",
        json={
            "summary_provider": "custom",
            "summary_base_url": "https://gateway.example.com/v1",
            "summary_model": "my-model",
        },
    )
    payload = _settings()
    assert payload["summary_base_url"] == "https://gateway.example.com/v1"
    assert payload["summary_model"] == "my-model"
    assert payload["summary_base_url_custom"] is True
    assert payload["summary_model_custom"] is True


def test_clearing_the_override_falls_back_to_env(monkeypatch):
    monkeypatch.setattr(app_settings, "deepseek_base_url", "https://gw.example.com/v1")
    client.patch("/api/settings", json={"summary_base_url": "https://custom.example.com/v1"})
    assert _settings()["summary_base_url"] == "https://custom.example.com/v1"

    client.patch("/api/settings", json={"summary_base_url": ""})
    assert _settings()["summary_base_url"] == "https://gw.example.com/v1"


def test_env_endpoint_still_wins_for_the_default_provider(monkeypatch):
    """网关部署：用户没动过界面时，地址仍然由 .env.local 决定。"""

    monkeypatch.setattr(app_settings, "deepseek_base_url", "https://gw.example.com/v1")
    monkeypatch.setattr(app_settings, "deepseek_model", "deepseek-reasoner")
    payload = _settings()
    assert payload["summary_base_url"] == "https://gw.example.com/v1"
    assert payload["summary_model"] == "deepseek-reasoner"


def test_unknown_provider_is_rejected():
    response = client.patch("/api/settings", json={"summary_provider": "definitely-not-real"})
    assert response.status_code == 422
    assert _settings()["summary_provider"] == "deepseek"


def test_endpoint_without_a_scheme_is_rejected():
    response = client.patch("/api/settings", json={"summary_base_url": "api.example.com/v1"})
    assert response.status_code == 422


def test_provider_catalog_lists_them_for_the_ui():
    payload = client.get("/api/summary-providers").json()
    assert payload["default"] == "deepseek"
    ids = [item["id"] for item in payload["providers"]]
    assert ids[0] == "deepseek"
    assert "custom" in ids
    deepseek = payload["providers"][0]
    assert deepseek["key_url"] == "https://platform.deepseek.com/api_keys"


def test_custom_provider_stays_empty_until_the_user_fills_it():
    """自定义服务商没有预设地址：宁可留空，也不能悄悄回落到 DeepSeek 官方。"""

    client.patch("/api/settings", json={"summary_provider": "custom", "summary_base_url": ""})
    payload = _settings()
    assert payload["summary_base_url"] == ""
    # 模型名同理：留空让用户从校验取回的清单里挑，别默认发 deepseek-chat 到别家网关
    assert payload["summary_model"] == ""


def test_submit_is_blocked_while_the_gateway_address_is_missing():
    client.patch("/api/settings", json={"summary_provider": "custom", "summary_base_url": ""})
    response = client.post(
        "/api/jobs",
        json={"source_type": "url", "source": "https://www.bilibili.com/video/BV1xx411c7mD"},
    )
    assert response.status_code == 400
    assert "接口地址" in response.text


def test_submit_is_blocked_while_the_model_name_is_missing():
    client.patch(
        "/api/settings",
        json={"summary_provider": "custom", "summary_base_url": "https://gateway.example.com/v1"},
    )
    response = client.post(
        "/api/jobs",
        json={"source_type": "url", "source": "https://www.bilibili.com/video/BV1xx411c7mD"},
    )
    assert response.status_code == 400
    assert "模型名" in response.text
