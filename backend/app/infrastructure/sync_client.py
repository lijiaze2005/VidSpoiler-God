"""把本机数据推给账号服务端的同步接口。"""

from __future__ import annotations

from typing import Any

import httpx

from app.config import settings


class SyncError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def push(payload: dict[str, Any], *, token: str) -> dict[str, Any]:
    url = settings.server_base_url.rstrip("/") + "/api/v1/sync/documents"
    headers = {"Authorization": f"Bearer {token}"}
    try:
        with httpx.Client(timeout=settings.server_timeout_seconds * 4) as client:
            response = client.post(url, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise SyncError("SERVER_UNREACHABLE", f"连不上账号服务端：{exc}") from exc
    if response.status_code == 401:
        raise SyncError("UNAUTHORIZED", "登录已过期，请重新登录后再同步")
    if response.status_code >= 400:
        raise SyncError("SERVER_ERROR", _detail(response))
    try:
        return response.json()
    except ValueError as exc:  # pragma: no cover - 服务端不该返回非 JSON
        raise SyncError("SERVER_ERROR", "账号服务端返回了无法解析的内容") from exc


def server_reachable() -> bool:
    url = settings.server_base_url.rstrip("/") + "/api/v1/health"
    try:
        with httpx.Client(timeout=5.0) as client:
            return client.get(url).status_code == 200
    except httpx.HTTPError:
        return False


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return f"同步失败（HTTP {response.status_code}）"
    if isinstance(body, dict) and isinstance(body.get("detail"), str):
        return body["detail"]
    return f"同步失败（HTTP {response.status_code}）"
