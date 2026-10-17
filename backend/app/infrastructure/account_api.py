"""账号服务端的客户端。

现在不再调用公网 Django：登录走 Supabase Auth，资料与额度走 Supabase
PostgREST/RPC。本机应用仍只暴露原来的 /api/account 接口，前端无需知道
Supabase 的协议细节。
"""

from __future__ import annotations

from typing import Any

from app.config import settings
from app.infrastructure.account_store import (
    read_refresh_token,
    read_session,
    read_user_id,
    save_session,
)
from app.infrastructure.supabase_api import (
    SupabaseError,
    client_from_settings,
    jwt_subject,
    normalize_account,
)

UNREACHABLE_MESSAGE = (
    "连不上 Supabase（{base}）：请检查网络，或确认 VTW_SUPABASE_URL 填写正确"
)
DEFAULT_RESET_PASSWORD = "12345678"


class AccountApiError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _translate(exc: SupabaseError) -> AccountApiError:
    if exc.code in {"UNREACHABLE", "NOT_CONFIGURED"}:
        return AccountApiError(
            "SERVER_UNREACHABLE",
            UNREACHABLE_MESSAGE.format(base=settings.supabase_url or "（未配置）")
            if exc.code == "UNREACHABLE"
            else str(exc),
        )
    if exc.code == "UNAUTHORIZED":
        return AccountApiError("UNAUTHORIZED", "登录已过期或被停用，请重新登录")
    message = str(exc)
    lowered = message.lower()
    if "invalid login credentials" in lowered:
        message = "手机号或密码不正确"
    elif "user already registered" in lowered:
        message = "该手机号已注册，请直接登录"
    elif "email not confirmed" in lowered:
        message = "Supabase 邮箱确认未关闭，请在 Auth 设置里关闭 Confirm email"
    return AccountApiError("SERVER_ERROR", message)


def _call(action):  # type: ignore[no-untyped-def]
    try:
        return action()
    except SupabaseError as exc:
        raise _translate(exc) from exc


def _retry_with_refresh(token: str, action):  # type: ignore[no-untyped-def]
    try:
        return action(token)
    except AccountApiError as exc:
        if exc.code != "UNAUTHORIZED":
            raise
        refreshed = refresh_access_token()
        if not refreshed:
            raise
        return action(refreshed)


def _user_id_from_token(token: str) -> str:
    return read_user_id() or jwt_subject(token) or ""


def _profile(token: str) -> dict[str, Any]:
    def read(current: str) -> dict[str, Any]:
        user_id = _user_id_from_token(current)
        if not user_id:
            raise AccountApiError("UNAUTHORIZED", "登录已过期，请重新登录")
        return _call(lambda: client_from_settings().profile(current, user_id))

    return _retry_with_refresh(token, read)


def _quota_payload(
    profile: dict[str, Any], *, estimated_seconds: float = 1.0
) -> dict[str, Any]:
    mode = str(profile.get("quota_mode") or "none")
    active = bool(profile.get("is_active", True))
    quota_minutes = int(profile.get("quota_minutes") or 0)
    used_minutes = round(float(profile.get("used_minutes") or 0.0), 3)
    unlimited = mode == "unlimited"
    remaining = (
        None
        if unlimited
        else max(quota_minutes - used_minutes, 0.0)
        if mode == "limited"
        else 0.0
    )
    needed = max(0.0, estimated_seconds) / 60
    if not active:
        allowed, reason = False, "账号已被停用，请联系管理员"
    elif unlimited:
        allowed, reason = True, ""
    elif mode != "limited":
        allowed, reason = False, "这个账号还没开通转写额度，请联系管理员开通"
    elif (remaining or 0.0) < needed:
        allowed, reason = (
            False,
            f"额度不够：这次预计要 {needed:.1f} 分钟，还剩 {remaining or 0.0:.1f} 分钟",
        )
    else:
        allowed, reason = True, ""
    return {
        "mode": mode,
        "allowed": allowed,
        "reason": reason,
        "remaining_minutes": remaining,
        "quota_minutes": quota_minutes,
        "used_minutes": used_minutes,
    }


def register(
    *, phone: str, password: str, password_confirm: str, nickname: str = ""
) -> dict[str, Any]:
    if password != password_confirm:
        raise AccountApiError("SERVER_ERROR", "两次输入的密码不一致")
    return _call(lambda: client_from_settings().sign_up(phone, password, nickname))


def login(*, phone: str, password: str) -> dict[str, Any]:
    return _call(lambda: client_from_settings().sign_in(phone, password))


def me(token: str) -> dict[str, Any]:
    body = _retry_with_refresh(
        token,
        lambda current: _call(lambda: client_from_settings().get_user(current)),
    )
    metadata = body.get("user_metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    return {
        "user": {
            "phone": str(metadata.get("phone") or ""),
            "nickname": str(metadata.get("nickname") or ""),
        }
    }


def request_password_reset(phone: str) -> dict[str, Any]:
    state = _call(
        lambda: client_from_settings().rpc(
            "request_password_reset",
            {"p_phone": normalize_account(phone)},
        )
    )
    if isinstance(state, dict):
        state = state.get("state") or state.get("request_password_reset")
    if isinstance(state, list):
        state = state[0] if state else "unknown"
    state = str(state or "unknown")
    if state == "unknown":
        return {
            "state": "unknown",
            "detail": "这个手机号还没有注册过，请检查号码，或先去注册一个账号",
        }
    if state == "done":
        return {
            "state": "done",
            "detail": (
                "已重置密码：管理员已把你的密码重置为初始密码 "
                f"{DEFAULT_RESET_PASSWORD}，请用它登录后立即修改成你自己的新密码"
            ),
        }
    return {
        "state": "requested",
        "detail": (
            "已提交重置申请，请等待管理员重置。重置后的初始密码是 "
            f"{DEFAULT_RESET_PASSWORD}，登录后请立即修改成你自己的新密码"
        ),
    }


def change_password(
    *, phone: str, old_password: str, new_password: str, new_password_confirm: str
) -> dict[str, Any]:
    if new_password != new_password_confirm:
        raise AccountApiError("SERVER_ERROR", "两次输入的新密码不一致")
    try:
        session = login(phone=phone, password=old_password)
        token = str(session.get("token") or "")
        if not token:
            raise AccountApiError("SERVER_ERROR", "登录服务没有返回凭证")
        _call(lambda: client_from_settings().update_password(token, new_password))
        try:
            client_from_settings().rpc(
                "clear_my_password_reset", {}, access_token=token
            )
        except SupabaseError:
            pass
        try:
            client_from_settings().sign_out(token)
        except SupabaseError:
            pass
    except AccountApiError as exc:
        if exc.code == "UNAUTHORIZED":
            raise AccountApiError("SERVER_ERROR", "手机号或原密码不正确") from exc
        raise
    return {"detail": "密码已更新，请用新密码登录"}


def quota(token: str) -> dict[str, Any]:
    return _quota_payload(_profile(token))


def quota_check(token: str, estimated_seconds: float = 0.0) -> dict[str, Any]:
    return _quota_payload(_profile(token), estimated_seconds=estimated_seconds)


def quota_spend(token: str, seconds: float) -> dict[str, Any]:
    def spend(current: str) -> Any:
        return _call(
            lambda: client_from_settings().rpc(
                "spend_minutes",
                {"p_seconds": max(0.0, float(seconds))},
                access_token=current,
            )
        )

    result = _retry_with_refresh(token, spend)
    if isinstance(result, list):
        result = result[0] if result else {}
    if not isinstance(result, dict):
        raise AccountApiError("SERVER_ERROR", "额度结算返回了无法解析的内容")
    return _quota_payload(result)


def refresh_access_token() -> str | None:
    refresh_token = read_refresh_token()
    if not refresh_token:
        return None
    try:
        session = client_from_settings().refresh(refresh_token)
    except SupabaseError:
        return None
    current = read_session() or {}
    token = str(session.get("token") or "")
    if not token:
        return None
    save_session(
        phone=str(current.get("phone") or ""),
        token=token,
        refresh_token=session.get("refresh_token") or refresh_token,
        user_id=str(current.get("user_id") or session.get("user_id") or ""),
        expires_at=session.get("expires_at"),
        server_base_url=settings.supabase_url,
    )
    return token


def logout(token: str) -> None:
    _call(lambda: client_from_settings().sign_out(token))


def health() -> bool:
    return client_from_settings().healthy()
