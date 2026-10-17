"""服务商预设清单。

默认是 DeepSeek：用户不选就什么都不用管，填个 Key 就能用。
其它项都是各家官方的 OpenAI 兼容地址——协议对得上就能直接调，
所以「换一家模型」在这里只是换一组预设，不需要改代码。
最后一项「自定义」留给中转站与自建网关：地址千奇百怪，只能让用户自己填。
"""

from __future__ import annotations

from urllib.parse import urlparse

from app.domain import ProviderSpec

DEFAULT_PROVIDER_ID = "deepseek"
CUSTOM_PROVIDER_ID = "custom"

# 官方 DeepSeek 的域名：只有指向它时才做 Key 格式预检
OFFICIAL_DEEPSEEK_HOSTS = ("api.deepseek.com",)

_PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        id=DEFAULT_PROVIDER_ID,
        label="DeepSeek",
        base_url="https://api.deepseek.com",
        model="deepseek-chat",
        key_url="https://platform.deepseek.com/api_keys",
        # 别再往里套括号：这行会整句被放进括号里显示
        hint="官方 Key 形如 sk- 加 32 位十六进制，共 35 位。",
    ),
    ProviderSpec(
        id="openai",
        label="OpenAI",
        base_url="https://api.openai.com/v1",
        model="gpt-4o-mini",
        key_url="https://platform.openai.com/api-keys",
        hint="需要能直连 api.openai.com 的网络；推理类模型要另填模型名。",
    ),
    ProviderSpec(
        id="dashscope",
        label="通义千问（阿里云百炼）",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        model="qwen-plus",
        key_url="https://bailian.console.aliyun.com/",
        hint="百炼控制台里创建 API-KEY。",
    ),
    ProviderSpec(
        id="moonshot",
        label="Kimi（月之暗面）",
        base_url="https://api.moonshot.cn/v1",
        model="kimi-latest",
        key_url="https://platform.moonshot.cn/console/api-keys",
        hint="",
    ),
    ProviderSpec(
        id="zhipu",
        label="智谱 GLM",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        model="glm-4-plus",
        key_url="https://open.bigmodel.cn/usercenter/apikeys",
        hint="",
    ),
    ProviderSpec(
        id="siliconflow",
        label="硅基流动",
        base_url="https://api.siliconflow.cn/v1",
        model="Qwen/Qwen3-8B",
        key_url="https://cloud.siliconflow.cn/account/ak",
        hint="一个 Key 能用它托管的多种开源模型。",
    ),
    ProviderSpec(
        id="volcengine",
        label="火山方舟（豆包）",
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        model="doubao-seed-1-6-250615",
        key_url="https://console.volcengine.com/ark",
        # 这行会整句被放进括号里显示，行内不要再套括号
        hint="模型名也可以填方舟的推理接入点 ID，以 ep- 开头。",
    ),
    ProviderSpec(
        id="openrouter",
        label="OpenRouter",
        base_url="https://openrouter.ai/api/v1",
        model="openai/gpt-4o-mini",
        key_url="https://openrouter.ai/keys",
        hint="一个 Key 能访问多家模型，模型名带厂商前缀。",
    ),
    ProviderSpec(
        id=CUSTOM_PROVIDER_ID,
        label="自定义 / 中转站",
        base_url="",
        model="",
        key_url=None,
        hint="填兼容 OpenAI 协议的网关地址，一般写到 /v1 为止。",
    ),
)


def list_providers() -> tuple[ProviderSpec, ...]:
    return _PROVIDERS


def get_provider(provider_id: str) -> ProviderSpec | None:
    for spec in _PROVIDERS:
        if spec.id == provider_id:
            return spec
    return None


def provider_label(provider_id: str | None) -> str:
    """给人看的服务商名字；认不出来的 id 一律按默认服务商称呼。"""

    spec = get_provider(provider_id or "") or get_provider(DEFAULT_PROVIDER_ID)
    return spec.label if spec else DEFAULT_PROVIDER_ID


def is_official_deepseek(base_url: str) -> bool:
    """地址是不是指向 DeepSeek 官方。

    只看地址不看用户选的服务商：网关部署会把默认服务商的地址也指到别处，
    这种情况下同样不该拿官方 Key 的格式去卡人。
    """

    host = (urlparse(base_url.strip()).hostname or "").lower()
    return host in OFFICIAL_DEEPSEEK_HOSTS
