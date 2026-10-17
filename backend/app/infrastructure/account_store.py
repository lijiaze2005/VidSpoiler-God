"""本机保存的登录态。

token 用 Windows DPAPI 加密（只有当前 Windows 用户能解开），与平台 Cookie 同一套办法；
手机号、到期时间这些不敏感的字段明文存，方便界面直接显示。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.config import settings
from app.infrastructure.credential_store import protect_secret, reveal_secret

SESSION_FILE = "session.json"


def _path() -> Path:
    return settings.data_dir / SESSION_FILE


def save_session(
    *,
    phone: str,
    token: str,
    expires_at: str | None,
    server_base_url: str,
    refresh_token: str | None = None,
    user_id: str | None = None,
) -> None:
    payload = {
        "phone": phone,
        "expires_at": expires_at,
        "server_base_url": server_base_url,
        "token": protect_secret(token),
        "user_id": user_id,
        "refresh_token": protect_secret(refresh_token) if refresh_token else None,
    }
    path = _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def read_session() -> dict[str, Any] | None:
    """返回不含 token 明文的信息；要 token 用 `read_token()`。"""

    payload = _read_raw()
    if not payload:
        return None
    return {
        "phone": payload.get("phone", ""),
        "expires_at": payload.get("expires_at"),
        "server_base_url": payload.get("server_base_url", ""),
        "user_id": payload.get("user_id", ""),
        "has_refresh_token": bool(payload.get("refresh_token")),
    }


def read_token() -> str | None:
    payload = _read_raw()
    if not payload:
        return None
    protected = payload.get("token")
    if not protected:
        return None
    try:
        return reveal_secret(protected)
    except Exception:  # noqa: BLE001 - 解密失败（换了 Windows 用户）就当没登录
        return None


def read_refresh_token() -> str | None:
    payload = _read_raw()
    if not payload:
        return None
    protected = payload.get("refresh_token")
    if not protected:
        return None
    try:
        return reveal_secret(protected)
    except Exception:  # noqa: BLE001
        return None


def read_user_id() -> str | None:
    payload = _read_raw()
    if not payload:
        return None
    value = payload.get("user_id")
    return value if isinstance(value, str) and value else None


def clear_session() -> bool:
    path = _path()
    if not path.exists():
        return False
    path.unlink()
    return True


def _read_raw() -> dict[str, Any] | None:
    path = _path()
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    return payload if isinstance(payload, dict) else None
