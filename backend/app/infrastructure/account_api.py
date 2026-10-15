"""账号服务端的客户端。

本机应用不直接连数据库，所有账号动作都通过这个模块调用服务端接口；
服务端地址来自 VTW_SERVER_BASE_URL，将来换成云主机只改配置。
"""

from __future__ import annotations

from typing import Any

import httpx

from app.config import settings

UNREACHABLE_MESSAGE = "连不上账号服务端（{base}）：请确认服务端已启动，或用 VTW_SERVER_BASE_URL 指向正确的地址"


class AccountApiError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _client() -> httpx.Client:
    return httpx.Client(
        base_url=settings.server_base_url.rstrip("/"),
        timeout=settings.server_timeout_seconds,
    )


def _call(method: str, path: str, *, json: dict[str, Any] | None = None, token: str | None = None) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        with _client() as client:
            response = client.request(method, path, json=json, headers=headers)
    except httpx.HTTPError as exc:
        raise AccountApiError(
            "SERVER_UNREACHABLE",
            UNREACHABLE_MESSAGE.format(base=settings.server_base_url),
        ) from exc
    if response.status_code >= 400:
        detail = _detail(response)
        code = "UNAUTHORIZED" if response.status_code == 401 else "SERVER_ERROR"
        raise AccountApiError(code, detail)
    if not response.content:
        return {}
    try:
        return response.json()
    except ValueError as exc:  # pragma: no cover - 服务端不该返回非 JSON
        raise AccountApiError("SERVER_ERROR", "账号服务端返回了无法解析的内容") from exc


def _detail(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return f"账号服务端返回 {response.status_code}"
    if isinstance(payload, dict):
        message = payload.get("detail")
        if isinstance(message, str) and message.strip():
            return message
    return f"账号服务端返回 {response.status_code}"


def register(
    *, phone: str, password: str, password_confirm: str, nickname: str = ""
) -> dict[str, Any]:
    return _call(
        "POST",
        "/api/v1/auth/register",
        json={
            "phone": phone,
            "password": password,
            "password_confirm": password_confirm,
            "nickname": nickname,
        },
    )


def login(*, phone: str, password: str) -> dict[str, Any]:
    return _call("POST", "/api/v1/auth/login", json={"phone": phone, "password": password})


def me(token: str) -> dict[str, Any]:
    return _call("GET", "/api/v1/auth/me", token=token)


def quota(token: str) -> dict[str, Any]:
    """这个账号的额度状态（付费门先按额度模拟）。"""

    return _call("GET", "/api/v1/auth/quota", token=token)


def quota_check(token: str, estimated_seconds: float = 0.0) -> dict[str, Any]:
    """转写前问服务端能不能跑；按预计时长拦。"""

    return _call(
        "POST",
        "/api/v1/auth/quota/check",
        json={"estimated_seconds": estimated_seconds},
        token=token,
    )


def quota_spend(token: str, seconds: float) -> dict[str, Any]:
    """跑完把实际时长报上去结算。"""

    return _call("POST", "/api/v1/auth/quota/spend", json={"seconds": seconds}, token=token)


def logout(token: str) -> None:
    _call("POST", "/api/v1/auth/logout", token=token)


def health() -> bool:
    try:
        with _client() as client:
            return client.get("/api/v1/health").status_code == 200
    except httpx.HTTPError:
        return False
