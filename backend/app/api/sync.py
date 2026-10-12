"""同步状态与手动触发。"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.application.sync_service import (
    META_LAST_ERROR,
    META_LAST_PUSH,
    pending_counts,
    push_once,
    read_state,
)
from app.infrastructure import sync_client
from app.infrastructure.account_store import read_session, read_token
from app.infrastructure.database import SessionLocal
from app.infrastructure.sync_client import SyncError

router = APIRouter(prefix="/api/sync", tags=["sync"])


def _status_payload() -> dict[str, Any]:
    session_info = read_session()
    # 登录态以本机有没有凭证为准：凭证还在就能同步（服务端失效时会在推送时返回 401）
    logged_in = bool(read_token())
    with SessionLocal() as session:
        pending = pending_counts(session)
        state = read_state(session)
    return {
        "logged_in": logged_in,
        "phone": (session_info or {}).get("phone", ""),
        "pending": pending,
        "last_push_at": state.get(META_LAST_PUSH) or None,
        "last_error": state.get(META_LAST_ERROR) or None,
        "server_reachable": sync_client.server_reachable(),
    }


@router.get("/status")
def sync_status() -> dict[str, Any]:
    return _status_payload()


@router.post("/run")
def sync_now() -> dict[str, Any]:
    """立即推一次：界面上的「立即同步」按钮与排查问题都用它。"""

    with SessionLocal() as session:
        try:
            result = push_once(session)
        except SyncError as exc:
            code = 401 if exc.code == "UNAUTHORIZED" else 503
            raise HTTPException(status_code=code, detail=str(exc)) from exc
    return {"result": result, "status": _status_payload()}
