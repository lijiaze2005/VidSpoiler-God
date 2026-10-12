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
                "尚未配置 DeepSeek API Key：请在仓库根目录的 .env.local 里填写 "
                "VTW_DEEPSEEK_API_KEY，保存后重启应用",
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
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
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
            raise DeepSeekError(DeepSeekError.AUTH, "DeepSeek API Key 无效，请检查 .env.local")
        if response.status_code == 402:
            raise DeepSeekError(DeepSeekError.QUOTA, "DeepSeek 账户余额不足")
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


def client_from_settings() -> DeepSeekClient:
    return DeepSeekClient(
        settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        model=settings.deepseek_model,
    )
