"""AI 总结的服务商预设。

预设是「用户不用手输接口地址」的那份清单：默认服务商是 DeepSeek，
其余项都是各家官方提供的 OpenAI 兼容地址。
"""

from app.infrastructure.provider_catalog import (
    CUSTOM_PROVIDER_ID,
    DEFAULT_PROVIDER_ID,
    get_provider,
    list_providers,
)


def test_default_provider_is_deepseek():
    assert DEFAULT_PROVIDER_ID == "deepseek"
    spec = get_provider(DEFAULT_PROVIDER_ID)
    assert spec is not None
    assert spec.label == "DeepSeek"
    assert spec.base_url == "https://api.deepseek.com"
    assert spec.model == "deepseek-chat"


def test_deepseek_points_at_its_key_page():
    spec = get_provider("deepseek")
    assert spec.key_url == "https://platform.deepseek.com/api_keys"


def test_presets_are_https_and_carry_a_default_model():
    for spec in list_providers():
        if spec.id == CUSTOM_PROVIDER_ID:
            continue
        assert spec.base_url.startswith("https://"), spec.id
        assert spec.key_url is not None and spec.key_url.startswith("https://"), spec.id
        assert spec.model, spec.id
        assert spec.label, spec.id


def test_custom_provider_leaves_the_address_to_the_user():
    spec = get_provider(CUSTOM_PROVIDER_ID)
    assert spec.base_url == ""
    assert spec.model == ""
    assert spec.key_url is None


def test_provider_ids_are_unique():
    ids = [spec.id for spec in list_providers()]
    assert len(ids) == len(set(ids))


def test_unknown_provider_has_no_spec():
    assert get_provider("definitely-not-a-provider") is None
