"""付费门的结算侧：把一次任务用掉的实际时长报给账号服务端。

门那边的检查（能不能跑）在 api/account.py，因为它要抛 HTTP 错误给界面；
这里只有一次网络上报，worker 收尾时调用，所以放在应用层，谁都能用。
"""

from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain import JobStatus
from app.infrastructure import account_api
from app.infrastructure.account_api import AccountApiError
from app.infrastructure.account_store import read_token
from app.infrastructure.models import Document, Job, utcnow

logger = logging.getLogger(__name__)


def settle_usage(seconds: float) -> bool:
    """按实际时长结算一次。

    报不上只记日志、不打断任务收尾——账可以稍后补，用户的产物不能因为这个卡住。
    返回 True 表示这次不用再报了（报成功，或者本来就没时长可报）。
    """

    if seconds <= 0:
        return True
    token = read_token()
    if not token:
        # 没登录：别盖章，等登录后由补报接手
        return False
    try:
        account_api.quota_spend(token, seconds)
        return True
    except AccountApiError as exc:
        logger.warning("本次用量没能上报（%.0f 秒）：%s", seconds, exc)
        return False


def settle_pending_usage(session: Session) -> dict[str, float]:
    """把之前没报上的用量补报掉。

    任务收尾时已经试过一次；那一次失败（服务端不通、程序正好被关掉、当时没登录）
    就靠这里兜。同步线程每跑一轮叫一次：欠账合并成一笔上报，成功才盖章，
    失败或没登录就原样留着等下一轮。
    """

    if not read_token():
        return {"reported": 0, "seconds": 0.0}

    rows = session.execute(
        select(Job.id, Document.duration_seconds)
        .join(Document, Job.document_id == Document.id)
        .where(
            Job.status == JobStatus.COMPLETED.value,
            Job.usage_reported_at.is_(None),
            Document.duration_seconds.is_not(None),
        )
    ).all()
    seconds = sum(float(row[1] or 0.0) for row in rows)
    if not rows or seconds <= 0:
        return {"reported": 0, "seconds": 0.0}

    if not settle_usage(seconds):
        return {"reported": 0, "seconds": 0.0}

    stamped = utcnow()
    for job_id, _ in rows:
        job = session.get(Job, job_id)
        if job is not None:
            job.usage_reported_at = stamped
    session.commit()
    logger.info("补报用量：%d 笔，共 %.1f 分钟", len(rows), seconds / 60)
    return {"reported": float(len(rows)), "seconds": seconds}
