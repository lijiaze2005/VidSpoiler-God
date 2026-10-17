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
CSRF_TRUSTED_ORIGINS = _env_list("VTW_SERVER_CSRF_TRUSTED_ORIGINS", "")
if _env_bool("VTW_SERVER_TRUST_PROXY", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
if _env_bool("VTW_SERVER_HTTPS", False):
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# 本地 Django 后台调用 Supabase Auth Admin API（封禁、重置密码）。
# service_role 只放在这里，绝不下发到客户端。
SUPABASE_URL = os.getenv("VTW_SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("VTW_SUPABASE_SERVICE_ROLE_KEY", "").strip()
SUPABASE_ADMIN_TIMEOUT = float(os.getenv("VTW_SUPABASE_ADMIN_TIMEOUT", "15"))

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
    "apps.cloud",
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

# 本地开发用 SQLite；填了 VTW_SERVER_DATABASE_URL 就用 Supabase/PostgreSQL。
def _database_config(url: str) -> dict:
    """解析连接串，并补上 Supabase Session Pooler 需要的 SSL 参数。"""

    from urllib.parse import parse_qs, unquote

    # 不用 urlparse：如果密码里带 []，标准解析器会把 [] 当成 IPv6 主机。
    # 这里按最后一个 @ 分用户信息和 host，兼容未编码的方括号/冒号。
    _scheme, separator, rest = url.partition("://")
    if not separator:
        raise ValueError("VTW_SERVER_DATABASE_URL 必须以 postgresql:// 开头")
    userinfo, at, host_path = rest.rpartition("@")
    if not at:
        raise ValueError("VTW_SERVER_DATABASE_URL 缺少用户名或主机")
    username, colon, password = userinfo.partition(":")
    if not colon:
        raise ValueError("VTW_SERVER_DATABASE_URL 缺少数据库密码")
    host_port, slash, path_query = host_path.partition("/")
    db_name, question, query_string = path_query.partition("?")
    if host_port.startswith("["):
        close = host_port.find("]")
        host = host_port[1:close]
        port = host_port[close + 2 :] if close >= 0 else ""
    else:
        host, _host_colon, port = host_port.partition(":")
    if not host:
        raise ValueError("VTW_SERVER_DATABASE_URL 缺少主机")
    query = parse_qs(query_string)
    sslmode = (
        os.getenv("VTW_SERVER_DB_SSLMODE", "").strip()
        or (query.get("sslmode") or ["require"])[0]
    )
    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": unquote(db_name) or "postgres",
        "USER": unquote(username),
        "PASSWORD": unquote(password),
        "HOST": host,
        "PORT": port or "5432",
        "CONN_MAX_AGE": int(os.getenv("VTW_SERVER_DB_CONN_MAX_AGE", "600")),
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {
            "sslmode": sslmode,
            "connect_timeout": int(os.getenv("VTW_SERVER_DB_CONNECT_TIMEOUT", "10")),
        },
    }


_database_url = os.getenv("VTW_SERVER_DATABASE_URL", "").strip()
if _database_url:
    DATABASES = {"default": _database_config(_database_url)}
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
SIMPLEUI_HOME_TITLE = "VidSpoiler"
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
                {
                    "name": "用户（Supabase）",
                    "url": "/admin/cloud/cloudprofile/",
                    "icon": "fas fa-users",
                },
                {
                    "name": "管理员账号",
                    "url": "/admin/accounts/user/",
                    "icon": "fas fa-user-gear",
                },
            ],
        },
        {
            "name": "云端数据",
            "icon": "fas fa-cloud",
            "models": [
                {
                    "name": "文案（云端副本）",
                    "url": "/admin/cloud/clouddocument/",
                    "icon": "fas fa-file-lines",
                },
                {
                    "name": "总结文档（云端副本）",
                    "url": "/admin/cloud/cloudsummary/",
                    "icon": "fas fa-file-signature",
                },
            ],
        },
        {
            "name": "同步记录",
            "icon": "fas fa-rotate",
            "models": [
                {
                    "name": "同步记录",
                    "url": "/admin/cloud/synclog/",
                    "icon": "fas fa-list-check",
                },
            ],
        },
    ],
}

