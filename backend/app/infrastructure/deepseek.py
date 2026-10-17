from __future__ import annotations

import time
from dataclasses import dataclass

import httpx

from app.config import settings

RETRY_DELAYS = (1.0, 4.0, 12.0)


class DeepSeekError(RuntimeError):
    """总结生成失败。code 直接给前端做分支，别让界面去解析文案。"""

    KEY_MISSING = "SUMMARY_KEY_MISSING"
    AUTH = "SUMMARY_AUTH"
    QUOTA = "SUMMARY_QUOTA"
    RATE_LIMIT = "SUMMARY_RATE_LIMIT"
    TIMEOUT = "SUMMARY_TIMEOUT"
    EMPTY = "SUMMARY_EMPTY"
    FAILED = "SUMMARY_FAILED"

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class Completion:
    text: str
    prompt_tokens: int
    completion_tokens: int


class DeepSeekClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str,
        model: str,
        timeout: float = 180.0,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ) -> None:
        if not api_key.strip():
            raise DeepSeekError(
                DeepSeekError.KEY_MISSING,
                "尚未配置总结用的 API Key：请在右上角设置里填写你的 Key（只保存在本机）",
            )
        self._api_key = api_key.strip()
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._timeout = timeout
        self._transport = transport
        self._sleep = sleep

    def complete(
        self, system: str, user: str, *, max_tokens: int, temperature: float = 0.3
    ) -> Completion:
        payload = self._payload(system, user, max_tokens=max_tokens, temperature=temperature)
        last: DeepSeekError | None = None
        for delay in (0.0, *RETRY_DELAYS):
            if delay:
                self._sleep(delay)
            try:
                return self._post(payload)
            except DeepSeekError as error:
                if error.code not in {
                    DeepSeekError.RATE_LIMIT,
                    DeepSeekError.TIMEOUT,
                    DeepSeekError.FAILED,
                }:
                    raise
                last = error
        raise last or DeepSeekError(DeepSeekError.FAILED, "生成失败")

    def complete_once(
        self, system: str, user: str, *, max_tokens: int, temperature: float = 0.3
    ) -> Completion:
        """只试一次的调用：给「尽力而为」的场景用（例如卡住时让模型挑下一步）。

        正式生成走 complete()，它按 RETRY_DELAYS 自动重试；这类辅助调用不值得为它
        等上十几秒——拿不到结果就当没这回事，按原来的方式收场。
        """

        return self._post(
            self._payload(system, user, max_tokens=max_tokens, temperature=temperature)
        )

    def _payload(
        self, system: str, user: str, *, max_tokens: int, temperature: float
    ) -> dict[str, object]:
        return {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }

    def _post(self, payload: dict[str, object]) -> Completion:
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(
                base_url=self._base_url, timeout=self._timeout, transport=self._transport
            ) as client:
                response = client.post("/chat/completions", json=payload, headers=headers)
        except httpx.TimeoutException as exc:
            raise DeepSeekError(DeepSeekError.TIMEOUT, "生成超时，可点击重试") from exc
        except httpx.HTTPError as exc:
            raise DeepSeekError(DeepSeekError.FAILED, f"生成服务暂时不可用：{exc}") from exc

        if response.status_code == 401:
            raise DeepSeekError(DeepSeekError.AUTH, "API Key 无效，请在设置里检查后重新填写")
        if response.status_code == 402:
            raise DeepSeekError(DeepSeekError.QUOTA, "账户余额不足（或额度已用完）")
        if response.status_code == 429:
            raise DeepSeekError(DeepSeekError.RATE_LIMIT, "生成服务繁忙，正在自动重试")
        if response.status_code >= 500:
            raise DeepSeekError(DeepSeekError.FAILED, "生成服务暂时不可用，正在自动重试")
        if response.status_code >= 400:
            raise DeepSeekError(
                DeepSeekError.FAILED, f"生成请求被拒绝（HTTP {response.status_code}）"
            )

        try:
            body = response.json()
            text = (body["choices"][0]["message"]["content"] or "").strip()
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise DeepSeekError(DeepSeekError.FAILED, "生成结果无法解析") from exc
        if not text:
            raise DeepSeekError(DeepSeekError.EMPTY, "生成结果为空，可点击重试")
        usage = body.get("usage") or {}
        return Completion(
            text=text,
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
        )


def client_from_settings(
    api_key: str = "", *, base_url: str = "", model: str = ""
) -> DeepSeekClient:
    """按「用户填的 → 环境变量」的顺序取参数建客户端。

    留空表示走 .env.local 的默认值，这样网关部署只改环境变量就能换服务商。
    """

    return DeepSeekClient(
        api_key or settings.deepseek_api_key,
        base_url=base_url or settings.deepseek_base_url,
        model=model or settings.deepseek_model,
    )


@dataclass(frozen=True, slots=True)
class ApiKeyProbe:
    """一次 Key 校验的结果：能不能用、给人看的一句话、顺带发现的模型清单。"""

    ok: bool
    message: str
    models: tuple[str, ...] = ()


def probe_api_key(
    api_key: str,
    *,
    base_url: str,
    timeout: float = 15.0,
    transport: httpx.BaseTransport | None = None,
) -> ApiKeyProbe:
    """校验一个 Key 能不能用，并尽量带回可选的模型清单。

    两个端点都是免费的，不消耗额度：`GET /models` 是 OpenAI 兼容协议的标准端点，
    各家网关基本都有，用它还能顺便列出模型名；`/user/balance` 是 DeepSeek 专有的，
    能报出余额，个别网关不实现 `/models` 时就靠它来确认鉴权。
    """

    key = (api_key or "").strip()
    if not key:
        return ApiKeyProbe(False, "Key 为空")
    headers = {"Authorization": f"Bearer {key}"}
    base = base_url.rstrip("/")
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            models_response = client.get(f"{base}/models", headers=headers)
            balance_response = client.get(f"{base}/user/balance", headers=headers)
    except httpx.TimeoutException:
        return ApiKeyProbe(False, "校验超时：连不上接口，请检查网络")
    except httpx.HTTPError as exc:
        return ApiKeyProbe(False, f"校验失败：{exc}")

    models = _model_ids(models_response)
    balance = _balance_text(balance_response)
    accepted = models_response.status_code == 200 or balance_response.status_code == 200
    if accepted:
        return ApiKeyProbe(True, f"Key 有效 · 余额 {balance}" if balance else "Key 有效", models)
    if 401 in {models_response.status_code, balance_response.status_code}:
        return ApiKeyProbe(False, "Key 无效：接口返回 401（Key 不对，或它不是这个接口的 Key）")
    return ApiKeyProbe(False, f"无法确认：接口返回 {models_response.status_code}")


def _model_ids(response: httpx.Response) -> tuple[str, ...]:
    """从 `GET /models` 的回应里挑出模型名，按网关给的顺序去重。"""

    if response.status_code != 200:
        return ()
    try:
        payload = response.json()
    except ValueError:
        return ()
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return ()
    names: list[str] = []
    for item in data:
        value = item.get("id") if isinstance(item, dict) else item
        if isinstance(value, str) and value.strip():
            names.append(value.strip())
    return tuple(dict.fromkeys(names))[:200]


def _balance_text(response: httpx.Response) -> str:
    """DeepSeek 的余额接口回应；别的服务商没这个端点，报不出余额就不报。"""

    if response.status_code != 200:
        return ""
    try:
        payload = response.json()
    except ValueError:
        return ""
    infos = payload.get("balance_infos") if isinstance(payload, dict) else None
    if not isinstance(infos, list) or not infos or not isinstance(infos[0], dict):
        return ""
    info = infos[0]
    total = info.get("total_balance")
    if total is None:
        return ""
    return f"{total} {info.get('currency', '')}".strip()
