"""把本机数据推给 Supabase 的同步 RPC。"""

from __future__ import annotations

from typing import Any

from app.infrastructure import account_api
from app.infrastructure.supabase_api import SupabaseError, client_from_settings


class SyncError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _translate(exc: SupabaseError) -> SyncError:
    if exc.code == "UNAUTHORIZED":
        return SyncError("UNAUTHORIZED", "登录已过期，请重新登录后再同步")
    if exc.code in {"UNREACHABLE", "NOT_CONFIGURED"}:
        return SyncError("SERVER_UNREACHABLE", str(exc))
    return SyncError("SERVER_ERROR", str(exc))


def push(payload: dict[str, Any], *, token: str) -> dict[str, Any]:
    try:
        result = client_from_settings().rpc(
            "sync_push",
            payload,
            access_token=token,
        )
    except SupabaseError as exc:
        if exc.code == "UNAUTHORIZED":
            refreshed = account_api.refresh_access_token()
            if refreshed:
                try:
                    result = client_from_settings().rpc(
                        "sync_push",
                        payload,
                        access_token=refreshed,
                    )
                except SupabaseError as retried:
                    raise _translate(retried) from retried
            else:
                raise _translate(exc) from exc
        else:
            raise _translate(exc) from exc
    if not isinstance(result, dict):
        raise SyncError("SERVER_ERROR", "同步服务返回了无法解析的内容")
    return result


def server_reachable() -> bool:
    return client_from_settings().healthy()
