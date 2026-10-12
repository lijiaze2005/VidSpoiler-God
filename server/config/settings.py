"""服务端配置。

约定：所有可调项都能用环境变量覆盖；本地开发直接用默认值就能跑起来，
部署时把 .env 里的值填上即可，不需要改代码。
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file() -> None:
    """读取 server/.env（存在才读）。只用十几行，不引入额外依赖。"""

    env_path = BASE_DIR / ".env"
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_env_file()


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str, default: str) -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


SECRET_KEY = os.getenv("VTW_SERVER_SECRET_KEY", "dev-only-secret-change-me")
DEBUG = _env_bool("VTW_SERVER_DEBUG", True)
ALLOWED_HOSTS = _env_list("VTW_SERVER_ALLOWED_HOSTS", "127.0.0.1,localhost")

INSTALLED_APPS = [
    # simpleui 必须排在 django.contrib.admin 前面才生效
    "simpleui",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "apps.accounts",
    "apps.sync",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# 本地开发用 SQLite；部署时把连接串填进 VTW_SERVER_DATABASE_URL
_database_url = os.getenv("VTW_SERVER_DATABASE_URL", "").strip()
if _database_url:
    DATABASES = {"default": {"ENGINE": "django.db.backends.postgresql", "OPTIONS": {}}}
    # 形如 postgres://user:pass@host:5432/dbname
    from urllib.parse import urlparse

    parsed = urlparse(_database_url)
    DATABASES["default"].update(
        NAME=parsed.path.lstrip("/"),
        USER=parsed.username or "",
        PASSWORD=parsed.password or "",
        HOST=parsed.hostname or "",
        PORT=str(parsed.port or 5432),
    )
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "var" / "server.sqlite3",
        }
    }

AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
     "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["apps.accounts.authentication.BearerTokenAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "EXCEPTION_HANDLER": "apps.accounts.errors.api_exception_handler",
    "UNAUTHENTICATED_USER": None,
}

LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "var" / "static"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# 同步接口是批量 JSON 上报：默认 2.5MB 偏小，会在我们自己的「单条不超过 2MB」
# 校验之前就把请求拒掉，用户只能看到 Django 的英文报错。放宽到这里，
# 具体每条的体积限制仍由 apps.sync 逐条检查并给出中文原因。
DATA_UPLOAD_MAX_MEMORY_SIZE = 16 * 1024 * 1024

# 登录凭证有效期（天）与单账号单次登录的设备标签长度上限
TOKEN_TTL_DAYS = int(os.getenv("VTW_SERVER_TOKEN_TTL_DAYS", "30"))
TOKEN_MAX_PER_USER = int(os.getenv("VTW_SERVER_TOKEN_MAX_PER_USER", "10"))
# 注册赠送的免费额度（分钟），计费阶段使用
SIGNUP_BONUS_MINUTES = int(os.getenv("VTW_SIGNUP_BONUS_MINUTES", "60"))

# 数据库目录：SQLite 需要先有 var/ 目录
(BASE_DIR / "var").mkdir(parents=True, exist_ok=True)

# 后台主题：django-simpleui
SIMPLEUI_HOME_TITLE = "视频总结助手"
SIMPLEUI_HOME_ICON = "fas fa-file-lines"
# 关掉首页的「快速操作」与「版本信息」面板，后台只留业务菜单
SIMPLEUI_HOME_QUICK = False
SIMPLEUI_HOME_INFO = False
# 关闭 simpleui 自身的统计上报（默认会向外发请求，这里不开）
SIMPLEUI_ANALYSIS = False
SIMPLEUI_DEFAULT_THEME = "element-blue.css"
# 侧边栏按业务分组，顺序与我们的实际使用一致
SIMPLEUI_CONFIG = {
    "system_keep": False,
    # 注意：不要设置 menu_display —— 它的语义是「只显示列表里的菜单」，
    # 给空列表会把侧边栏整个过滤空（踩过一次）。
    "dynamic": False,
    "menus": [
        {
            # 不带 models 的条目在 simpleui 里就是一条链接；newTab 让它在新标签页打开
            # （不加 newTab 的话会在后台内部开一个 iframe 标签，地址栏还停在 /admin/）
            "name": "返回软件界面",
            "icon": "fas fa-arrow-left",
            "url": "/",
            "newTab": True,
        },
        {
            "name": "账号",
            "icon": "fas fa-user-shield",
            "models": [
                {"name": "用户", "url": "/admin/accounts/user/", "icon": "fas fa-users"},
                {"name": "登录凭证", "url": "/admin/accounts/authtoken/", "icon": "fas fa-key"},
            ],
        },
        {
            "name": "云端数据",
            "icon": "fas fa-cloud",
            "models": [
                {
                    "name": "文案（云端副本）",
                    "url": "/admin/sync/clouddocument/",
                    "icon": "fas fa-file-lines",
                },
                {
                    "name": "总结文档（云端副本）",
                    "url": "/admin/sync/cloudsummary/",
                    "icon": "fas fa-file-signature",
                },
            ],
        },
        {
            "name": "同步记录",
            "icon": "fas fa-rotate",
            "models": [
                {"name": "同步记录", "url": "/admin/sync/synclog/", "icon": "fas fa-list-check"},
            ],
        },
    ],
}

