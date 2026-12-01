"""数据空间：一台电脑上每个账号一套自己的数据，互相看不见。

目录长这样（模型与更新包共享，不然几百兆的模型会按账号复制好几份）：

    %LOCALAPPDATA%\\VideoTranscriptWorkbench\\
    ├── accounts\\<手机号>\\  workbench.db / covers / inbox / work
    ├── accounts\\_anon\\     没登录时用的空空间
    ├── models\\  updates\\    共享
    └── session.json         当前登录的是谁

没登录时给一个空空间而不是报错：界面本来就挡在登录页，接口拿到的是空库，
也就看不到任何账号的内容——这正是我们要的效果。

升级前直接躺在数据目录根下的那套文件（workbench.db / covers / ...）不再被读取，
应用也不会去动它们：那是上一个版本的数据，留在原地等用户自己处理。
"""

from __future__ import annotations

import logging
from pathlib import Path

from app.config import settings

logger = logging.getLogger(__name__)

ACCOUNTS_DIR_NAME = "accounts"
# 本地单机版固定使用的本地空间名：不区分账号，所有数据都落在这一套库目录里。
LOCAL_KEY = "_local"


def accounts_root() -> Path:
    return settings.data_dir / ACCOUNTS_DIR_NAME


def current_account_key() -> str | None:
    """当前登录账号的手机号；没登录返回 None。

    登录态存在本机（加密），这里是唯一读取入口——切账号就是换这个值，
    所有数据路径都跟着它走。
    """

    from app.infrastructure.account_store import read_session

    try:
        session = read_session()
    except Exception:  # 登录态文件坏了就当没登录，别让整个应用起不来
        logger.warning("读取本机登录态失败，按未登录处理", exc_info=True)
        return None
    phone = str((session or {}).get("phone") or "").strip()
    return phone or None


def workspace_key() -> str:
    """当前数据空间的名字：本地单机版固定为本地空间，不再随登录账号变化。"""

    return LOCAL_KEY


def workspace_dir(key: str | None = None) -> Path:
    return accounts_root() / (key or workspace_key())
