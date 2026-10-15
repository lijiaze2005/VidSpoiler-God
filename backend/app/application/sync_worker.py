"""后台同步线程：把本机产生的文案与总结稿推给账号服务端。

同步失败不影响本机使用：只记状态、按指数退避重试，用户该干活照干活。
"""

from __future__ import annotations

import logging
import threading

from app.application.sync_service import META_LAST_ERROR, push_once, read_state
from app.application.entitlement import settle_pending_usage
from app.infrastructure.account_store import read_token
from app.infrastructure.database import SessionLocal
from app.infrastructure.sync_client import SyncError

logger = logging.getLogger(__name__)

IDLE_INTERVAL = 15.0
MAX_BACKOFF = 300.0


class SyncWorker:
    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._interval = IDLE_INTERVAL

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="cloud-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(self._interval)
            if self._stop.is_set():
                break
            try:
                pushed = self.tick()
            except SyncError as exc:
                # 连不上或登录过期：退避重试，别把日志刷爆
                self._interval = min(MAX_BACKOFF, self._interval * 2)
                logger.info("同步未完成（%s），%.0f 秒后重试", exc, self._interval)
                continue
            except Exception:
                logger.exception("同步出错")
                self._interval = min(MAX_BACKOFF, self._interval * 2)
                continue
            self._interval = IDLE_INTERVAL
            if pushed:
                logger.info("已同步 %s 条到云端", pushed)

    def tick(self) -> int:
        """推送一批；返回本次推送条数（未登录或无内容时为 0）。"""

        if not read_token():
            self._interval = IDLE_INTERVAL
            return 0
        with SessionLocal() as session:
            # 先把欠着的用量补上，再推内容：账目比内容更怕漏
            settle_pending_usage(session)
            result = push_once(session)
            if not result["pushed"]:
                # 没有待同步内容时也顺手把错误状态清干净
                state = read_state(session)
                if state.get(META_LAST_ERROR):
                    logger.debug("同步状态：%s", state[META_LAST_ERROR])
            return int(result["pushed"])


sync_worker = SyncWorker()

