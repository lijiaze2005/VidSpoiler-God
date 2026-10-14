import httpx
import pytest

from app.infrastructure.deepseek import DeepSeekClient, DeepSeekError


def _client(handler, **kwargs):
    return DeepSeekClient(
        "sk-test",
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        transport=httpx.MockTransport(handler),
        sleep=lambda _seconds: None,
        **kwargs,
    )


def test_complete_returns_text_and_usage():
    def handler(request):
        assert request.headers["Authorization"] == "Bearer sk-test"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "## 一句话摘要\n内容"}}],
                "usage": {"prompt_tokens": 120, "completion_tokens": 45},
            },
        )

    result = _client(handler).complete("系统", "用户", max_tokens=1000)
    assert result.text.startswith("## 一句话摘要")
    assert (result.prompt_tokens, result.completion_tokens) == (120, 45)


def test_missing_key_raises_key_missing():
    with pytest.raises(DeepSeekError) as excinfo:
        DeepSeekClient("", base_url="https://api.deepseek.com", model="deepseek-chat")
    assert excinfo.value.code == DeepSeekError.KEY_MISSING
    # Key 现在在应用的设置页里填（加密存本机），提示语指向那里
    assert "设置" in str(excinfo.value)


def test_401_maps_to_auth_without_retry():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(401, json={"error": {"message": "invalid key"}})

    with pytest.raises(DeepSeekError) as excinfo:
        _client(handler).complete("s", "u", max_tokens=10)
    assert excinfo.value.code == DeepSeekError.AUTH
    assert len(calls) == 1


def test_402_maps_to_quota():
    def handler(request):
        return httpx.Response(402, json={"error": {"message": "Insufficient Balance"}})

    with pytest.raises(DeepSeekError) as excinfo:
        _client(handler).complete("s", "u", max_tokens=10)
    assert excinfo.value.code == DeepSeekError.QUOTA


def test_rate_limit_retries_then_succeeds():
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) < 3:
            return httpx.Response(429, json={"error": {"message": "rate"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "好"}}], "usage": {}})

    assert _client(handler).complete("s", "u", max_tokens=10).text == "好"
    assert len(calls) == 3


def test_rate_limit_gives_up_after_three_retries():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json={"error": {"message": "rate"}})

    with pytest.raises(DeepSeekError) as excinfo:
        _client(handler).complete("s", "u", max_tokens=10)
    assert excinfo.value.code == DeepSeekError.RATE_LIMIT
    # 首次 + 3 次重试
    assert len(calls) == 4


def test_timeout_maps_to_timeout_code():
    def handler(request):
        raise httpx.ReadTimeout("timeout", request=request)

    with pytest.raises(DeepSeekError) as excinfo:
        _client(handler).complete("s", "u", max_tokens=10)
    assert excinfo.value.code == DeepSeekError.TIMEOUT


def test_empty_content_maps_to_empty():
    def handler(request):
        return httpx.Response(200, json={"choices": [{"message": {"content": "   "}}], "usage": {}})

    with pytest.raises(DeepSeekError) as excinfo:
        _client(handler).complete("s", "u", max_tokens=10)
    assert excinfo.value.code == DeepSeekError.EMPTY


def test_server_error_retries_then_fails():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(500, json={"error": {"message": "boom"}})

    with pytest.raises(DeepSeekError) as excinfo:
        _client(handler).complete("s", "u", max_tokens=10)
    assert excinfo.value.code == DeepSeekError.FAILED
    assert len(calls) == 4
