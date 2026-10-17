"""测试专用配置。

server/.env 可能已经指向 Supabase；测试一律改用本地 SQLite，避免 pytest
在云端创建/删除测试库。
"""

from .settings import *
from .settings import BASE_DIR

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "var" / "test.sqlite3",
    }
}
