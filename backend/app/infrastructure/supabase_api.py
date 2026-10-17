"""Supabase 的最小 HTTP 适配层。

客户端不依赖公网 Django：登录走 Supabase Auth，数据走 PostgREST/RPC。
这里只放协议细节，账号状态与同步业务仍留在 application 层。
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

import httpx

from app.config import settings


class SupabaseError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def normalize_account(raw: str) -> str:
    return re.sub(r"[\s\-]", "", raw or "").strip()


def synthetic_email(phone: str) -> str:
    """把任意手机号/账号字符稳定映射成 Supabase 可接受的邮箱。

    不要求手机号真实，也不发短信；用哈希避免中文、空格等字符被 Auth 拒绝。
    """

    seed = normalize_account(phone).encode("utf-8")
    return f"{hashlib.sha256(seed).hexdigest()[:32]}@vtw.local"


def jwt_subject(token: str) -> str | None:
    """读取 Supabase JWT 的 sub；只用于定位 profile，不做本地验签。"""

    parts = (token or "").split(".")
    if len(parts) != 3:
        return None
    payload = parts[1]
    try:
        padded = payload + "=" * (-len(payload) % 4)
        body = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except (ValueError, UnicodeDecodeError):
        return None
    subject = body.get("sub") if isinstance(body, dict) else None
    return subject if isinstance(subject, str) and subject else None


def _iso_expiry(body: dict[str, Any]) -> str | None:
    expires_at = body.get("expires_at")
    if isinstance(expires_at, (int, float)):
        return datetime.fromtimestamp(float(expires_at), UTC).isoformat().replace("+00:00", "Z")
    expires_in = body.get("expires_in")
    if isinstance(expires_in, (int, float)):
        return datetime.fromtimestamp(
            datetime.now(UTC).timestamp() + float(expires_in), UTC
        ).isoformat().replace("+00:00", "Z")
    return None


def session_payload(body: dict[str, Any], phone: str) -> dict[str, Any]:
    """把 Supabase Auth 的响应转成客户端现有登录接口的会话形状。"""

    data = body.get("session") if isinstance(body.get("session"), dict) else body
    access_token = data.get("access_token")
    if not isinstance(access_token, str) or not access_token:
        raise SupabaseError(
            "CONFIRM_EMAIL",
            "Supabase 注册成功但没有返回登录态：请在 Supabase Auth 设置里关闭 Confirm email",
        )
    user = data.get("user") if isinstance(data.get("user"), dict) else {}
    metadata = user.get("user_metadata") if isinstance(user.get("user_metadata"), dict) else {}
    return {
        "token": access_token,
        "refresh_token": data.get("refresh_token"),
        "expires_at": _iso_expiry(data),
        "user_id": user.get("id") or jwt_subject(access_token),
        "user": {
            "phone": str(metadata.get("phone") or normalize_account(phone)),
            "nickname": str(metadata.get("nickname") or ""),
        },
    }


class SupabaseClient:
    def __init__(
        self,
        base_url: str,
        anon_key: str,
        *,
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.anon_key = (anon_key or "").strip()
        self.timeout = timeout
        self.transport = transport

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        access_token: str | None = None,
        params: dict[str, str] | None = None,
    ) -> Any:
        if not self.base_url or not self.anon_key:
            raise SupabaseError(
                "NOT_CONFIGURED",
                "尚未配置 Supabase：请填写 VTW_SUPABASE_URL 与 VTW_SUPABASE_ANON_KEY",
            )
        headers = {
            "apikey": self.anon_key,
            "Content-Type": "application/json",
            "Authorization": f"Bearer {access_token or self.anon_key}",
        }
        try:
            with httpx.Client(
                base_url=self.base_url,
                headers=headers,
                timeout=self.timeout,
                transport=self.transport,
            ) as client:
                response = client.request(method, path, json=json_body, params=params)
        except httpx.HTTPError as exc:
            raise SupabaseError(
                "UNREACHABLE",
                f"连不上 Supabase（{self.base_url}）：{exc}",
            ) from exc
        if response.status_code >= 400:
            detail = _error_detail(response)
            code = "UNAUTHORIZED" if response.status_code in {401, 403} else "SERVER_ERROR"
            raise SupabaseError(code, detail)
        if not response.content:
            return {}
        try:
            return response.json()
        except ValueError as exc:
            raise SupabaseError("SERVER_ERROR", "Supabase 返回了无法解析的内容") from exc

    def sign_up(self, phone: str, password: str, nickname: str = "") -> dict[str, Any]:
        body = self._request(
            "POST",
            "/auth/v1/signup",
            json_body={
                "email": synthetic_email(phone),
                "password": password,
                "data": {"phone": normalize_account(phone), "nickname": nickname},
            },
        )
        return session_payload(body, phone)

    def sign_in(self, phone: str, password: str) -> dict[str, Any]:
        body = self._request(
            "POST",
            "/auth/v1/token",
            params={"grant_type": "password"},
            json_body={"email": synthetic_email(phone), "password": password},
        )
        return session_payload(body, phone)

    def refresh(self, refresh_token: str) -> dict[str, Any]:
        body = self._request(
            "POST",
            "/auth/v1/token",
            params={"grant_type": "refresh_token"},
            json_body={"refresh_token": refresh_token},
        )
        return session_payload(body, "")

    def get_user(self, access_token: str) -> dict[str, Any]:
        body = self._request("GET", "/auth/v1/user", access_token=access_token)
        return body if isinstance(body, dict) else {}

    def sign_out(self, access_token: str) -> None:
        self._request("POST", "/auth/v1/logout", access_token=access_token)

    def update_password(self, access_token: str, password: str) -> dict[str, Any]:
        body = self._request(
            "PUT",
            "/auth/v1/user",
            access_token=access_token,
            json_body={"password": password},
        )
        return body if isinstance(body, dict) else {}

    def profile(self, access_token: str, user_id: str) -> dict[str, Any]:
        rows = self._request(
            "GET",
            "/rest/v1/profiles",
            access_token=access_token,
            params={
                "select": "id,phone,nickname,is_active,quota_mode,quota_minutes,used_minutes,reset_state",
                "id": f"eq.{user_id}",
                "limit": "1",
            },
        )
        if not isinstance(rows, list) or not rows:
            raise SupabaseError("PROFILE_MISSING", "Supabase 里没有这个账号的资料")
        return rows[0]

    def rpc(
        self, name: str, payload: dict[str, Any], *, access_token: str | None = None
    ) -> Any:
        return self._request(
            "POST",
            f"/rest/v1/rpc/{name}",
            json_body=payload,
            access_token=access_token,
        )

    def healthy(self) -> bool:
        if not self.base_url or not self.anon_key:
            return False
        try:
            with httpx.Client(
                base_url=self.base_url,
                headers={"apikey": self.anon_key},
                timeout=5.0,
                transport=self.transport,
            ) as client:
                return client.get("/auth/v1/health").status_code == 200
        except httpx.HTTPError:
            return False


def _error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return f"Supabase 返回 {response.status_code}"
    if isinstance(body, dict):
        for key in ("msg", "message", "error_description", "error"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return f"Supabase 返回 {response.status_code}"


def client_from_settings() -> SupabaseClient:
    return SupabaseClient(
        settings.supabase_url,
        settings.supabase_anon_key,
        timeout=settings.supabase_timeout_seconds,
    )
