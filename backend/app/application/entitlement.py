"""付费门的结算侧：把一次任务用掉的实际时长报给账号服务端。

门那边的检查（能不能跑）在 api/account.py，因为它要抛 HTTP 错误给界面；
这里只有一次网络上报，worker 收尾时调用，所以放在应用层，谁都能用。
"""

from __future__ import annotations

import logging

from app.infrastructure import account_api
from app.infrastructure.account_api import AccountApiError
from app.infrastructure.account_store import read_token

logger = logging.getLogger(__name__)


def settle_usage(seconds: float) -> bool:
    """按实际时长结算一次。

    报不上只记日志、不打断任务收尾——账可以稍后补，用户的产物不能因为这个卡住。
    返回 True 表示这次不用再报了（报成功，或者本来就没时长可报）。
    """

    token = read_token()
    if not token or seconds <= 0:
        return True
    try:
        account_api.quota_spend(token, seconds)
        return True
    except AccountApiError as exc:
        logger.warning("本次用量没能上报（%.0f 秒）：%s", seconds, exc)
        return False
