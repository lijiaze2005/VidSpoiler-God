"""调用 Supabase Auth Admin API 的本地管理客户端。"""

from __future__ import annotations

import httpx
from django.conf import settings


class SupabaseAdminError(RuntimeError):
    pass


class SupabaseAdminClient:
    def __init__(
        self,
        base_url: str,
        service_role_key: str,
        *,
        timeout: float = 15.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = (base_url or "").rstrip("/")
        self.service_role_key = (service_role_key or "").strip()
        self.timeout = timeout
        self.transport = transport

    @classmethod
    def from_settings(cls) -> SupabaseAdminClient:
        base_url = getattr(settings, "SUPABASE_URL", "")
        key = getattr(settings, "SUPABASE_SERVICE_ROLE_KEY", "")
        if not base_url or not key:
            raise SupabaseAdminError(
                "尚未配置 VTW_SUPABASE_URL 或 VTW_SUPABASE_SERVICE_ROLE_KEY"
            )
        return cls(base_url, key, timeout=settings.SUPABASE_ADMIN_TIMEOUT)

    def _request(self, method: str, path: str, json_body: dict | None = None) -> dict:
        if not self.base_url or not self.service_role_key:
            raise SupabaseAdminError(
                "尚未配置 VTW_SUPABASE_URL 或 VTW_SUPABASE_SERVICE_ROLE_KEY"
            )
        headers = {
            "apikey": self.service_role_key,
            "Authorization": f"Bearer {self.service_role_key}",
            "Content-Type": "application/json",
        }
        try:
            with httpx.Client(
                base_url=self.base_url,
                headers=headers,
                timeout=self.timeout,
                transport=self.transport,
            ) as client:
                response = client.request(method, path, json=json_body)
        except httpx.HTTPError as exc:
            raise SupabaseAdminError(f"连不上 Supabase Admin API：{exc}") from exc
        if response.status_code >= 400:
            raise SupabaseAdminError(
                f"{_detail(response)}（HTTP {response.status_code}）"
            )
        if not response.content:
            return {}
        try:
            body = response.json()
        except ValueError as exc:
            raise SupabaseAdminError("Supabase Admin API 返回了无法解析的内容") from exc
        return body if isinstance(body, dict) else {}

    def update_user(self, user_id: str, payload: dict) -> dict:
        return self._request("PUT", f"/auth/v1/admin/users/{user_id}", payload)

    def ban_user(self, user_id: str) -> dict:
        return self.update_user(user_id, {"ban_duration": "876000h"})

    def unban_user(self, user_id: str) -> dict:
        return self.update_user(user_id, {"ban_duration": "none"})

    def reset_password(self, user_id: str, password: str) -> dict:
        return self.update_user(user_id, {"password": password})

    def sign_out_user(self, user_id: str) -> None:
        """吊销该用户的刷新会话；旧版本 Admin API 没有这个端点时忽略 404。"""

        try:
            self._request("POST", f"/auth/v1/admin/users/{user_id}/logout")
        except SupabaseAdminError as exc:
            if "404" not in str(exc):
                raise


def _detail(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return f"Supabase Admin API 返回 {response.status_code}"
    if isinstance(body, dict):
        for key in ("msg", "message", "error_description", "error"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return f"Supabase Admin API 返回 {response.status_code}"
