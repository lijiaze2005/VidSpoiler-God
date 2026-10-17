"""账号相关接口：登录、注册、额度、退出。

用户端只认本机应用这一个地址；管理后台是**另一个应用**，直连账号服务端访问，
本机应用不再转发 `/admin`，用户端也就没有任何通往后台的入口。
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.config import settings
from app.infrastructure import account_api
from app.infrastructure.account_api import AccountApiError
from app.infrastructure.account_store import clear_session, read_session, read_token, save_session
from app.infrastructure.database import init_database

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/account", tags=["account"])


class RegisterPayload(BaseModel):
    phone: str = Field(min_length=1, max_length=20)
    password: str = Field(min_length=8, max_length=128)
    password_confirm: str = Field(min_length=8, max_length=128)
    nickname: str = Field(default="", max_length=40)


class LoginPayload(BaseModel):
    phone: str = Field(min_length=1, max_length=20)
    password: str = Field(min_length=1, max_length=128)


class PasswordResetRequestPayload(BaseModel):
    """忘记密码：只收手机号，用户此时根本登不进来，问他密码没有意义。"""

    phone: str = Field(min_length=1, max_length=20)


class PasswordChangePayload(BaseModel):
    phone: str = Field(min_length=1, max_length=20)
    old_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=8, max_length=128)
    new_password_confirm: str = Field(min_length=8, max_length=128)


@router.get("")
def account_status() -> dict[str, Any]:
    """本机登录态：界面据此决定是显示登录页还是主界面。"""

    session = read_session()
    reachable = account_api.health()
    if session is None:
        return {
            "logged_in": False,
            "phone": "",
            "expires_at": None,
            "server_base_url": settings.supabase_url,
            "server_reachable": reachable,
        }
    token = read_token()
    logged_in = bool(token) and session.get("server_base_url") == settings.supabase_url
    if logged_in and reachable:
        try:
            account_api.me(token or "")
        except AccountApiError as exc:
            if exc.code == "UNAUTHORIZED":
                # 凭证在服务端已经失效（被踢下线或过期）：本机也清掉，让用户重新登录
                clear_session()
                logged_in = False
    return {
        "logged_in": logged_in,
        "phone": session.get("phone", ""),
        "expires_at": session.get("expires_at"),
        "server_base_url": settings.supabase_url,
        "server_reachable": reachable,
    }


def require_login() -> str:
    """提交任务前的登录门。

    只拦「消耗额度的动作」：看本机已有文案、编辑、导出都不受影响——
    用户已经拿到的东西不该因为没登录就被扣住。
    """

    token = read_token()
    if not token:
        raise HTTPException(status_code=401, detail="请先登录账号，再提交任务")
    return token


# 没开通额度的账号，提示要说到点子上：是「没开通」而不是「出错了」
QUOTA_MISSING = "这个账号还没开通转写额度，请联系管理员开通"


def require_quota(estimated_seconds: float = 0.0) -> dict[str, Any]:
    """转写前的付费门（先按额度模拟）。

    门立在这里、不在界面上：本机所有消耗算力的入口都得过这一关，和本机有没有
    文件无关。服务端说了算，封号、未开通、额度用尽三种情况都会在这一步被挡住。
    """

    token = require_login()
    try:
        status = account_api.quota_check(token, estimated_seconds)
    except AccountApiError as exc:
        code = 503 if exc.code == "SERVER_UNREACHABLE" else 401
        raise HTTPException(status_code=code, detail=str(exc)) from exc
    if not status.get("allowed"):
        raise HTTPException(
            status_code=402, detail=str(status.get("reason") or QUOTA_MISSING)
        )
    return status




@router.post("/register")
def account_register(payload: RegisterPayload) -> dict[str, Any]:
    with _translate_errors():
        return _start_session(
            account_api.register(
                phone=payload.phone,
                password=payload.password,
                password_confirm=payload.password_confirm,
                nickname=payload.nickname,
            )
        )


@router.post("/login")
def account_login(payload: LoginPayload) -> dict[str, Any]:
    with _translate_errors():
        return _start_session(
            account_api.login(phone=payload.phone, password=payload.password)
        )


@router.post("/logout")
def account_logout() -> dict[str, Any]:
    token = read_token()
    if token:
        try:
            account_api.logout(token)
        except AccountApiError:
            # 服务端不可达也要让用户能退出本机登录态
            pass
    clear_session()
    # 退出后回到「没登录」的空空间，顺手也把它的表建好
    init_database()
    return {"logged_in": False}


@router.post("/password/reset-request")
def account_password_reset_request(payload: PasswordResetRequestPayload) -> dict[str, Any]:
    """忘记密码：提交申请并取回进度（等管理员 / 已重置）。"""

    with _translate_errors():
        return account_api.request_password_reset(payload.phone)


@router.post("/password/change")
def account_password_change(payload: PasswordChangePayload) -> dict[str, Any]:
    """登录页自助改密码。改的是服务端的密码，本机登录态不参与，也不落盘。"""

    with _translate_errors():
        return account_api.change_password(
            phone=payload.phone,
            old_password=payload.old_password,
            new_password=payload.new_password,
            new_password_confirm=payload.new_password_confirm,
        )


@router.get("/balance")
def account_balance() -> dict[str, Any]:
    """余额：计费阶段才会返回真实数字，现在先明确告诉界面「还没接入」。"""

    return {"balance_seconds": None, "note": "计费将在下一阶段接入"}




def _start_session(payload: dict[str, Any]) -> dict[str, Any]:
    token = payload.get("token")
    user = payload.get("user") or {}
    if not token:
        raise HTTPException(status_code=502, detail="账号服务端没有返回登录凭证")
    save_session(
        phone=str(user.get("phone", "")),
        token=str(token),
        expires_at=payload.get("expires_at"),
        server_base_url=settings.supabase_url,
        refresh_token=payload.get("refresh_token"),
        user_id=payload.get("user_id"),
    )
    # 换账号就是换数据空间：先把新空间的表建好，后面的请求才不会撞上「没有这张表」
    init_database()
    return {
        "logged_in": True,
        "phone": user.get("phone", ""),
        "nickname": user.get("nickname", ""),
        "expires_at": payload.get("expires_at"),
    }


class _translate_errors:
    """把服务端的错误码翻成对用户有意义的 HTTP 状态码与中文说明。

    服务端返回的 `detail` 本来就是给用户看的（例如「该手机号已注册，请直接登录」），
    这里只负责挑状态码，不重新编文案。
    """

    def __enter__(self) -> None:
        return None

    def __exit__(self, exc_type, exc, _tb) -> bool:  # type: ignore[no-untyped-def]
        if isinstance(exc, AccountApiError):
            code = 503 if exc.code == "SERVER_UNREACHABLE" else 401 if exc.code == "UNAUTHORIZED" else 400
            raise HTTPException(status_code=code, detail=str(exc)) from exc
        return False


