"""面向浏览器的账号页面：注册、登录、我的账号。

桌面端软件走的是同一套接口（Bearer 凭证），这里用的是 Django 的会话登录——
两种入口、同一份用户数据，规则也复用同一个序列化器，避免两处校验各写一套。
"""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.views import redirect_to_login
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from .models import User
from .serializers import RegisterSerializer

LOGIN_PAGE = "accounts:login"


def home(request: HttpRequest) -> HttpResponse:
    return render(request, "accounts/home.html")


@require_http_methods(["GET", "POST"])
def register(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect("accounts:account")
    errors: dict[str, str] = {}
    values = {"phone": "", "nickname": ""}
    if request.method == "POST":
        values = {
            "phone": (request.POST.get("phone") or "").strip(),
            "nickname": (request.POST.get("nickname") or "").strip(),
        }
        serializer = RegisterSerializer(
            data={
                "phone": values["phone"],
                "nickname": values["nickname"],
                "password": request.POST.get("password") or "",
                "password_confirm": request.POST.get("password_confirm") or "",
            }
        )
        if serializer.is_valid():
            user = serializer.save()
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            messages.success(request, "注册成功，已为你登录")
            return redirect("accounts:account")
        errors = _flatten_errors(serializer.errors)
    return render(
        request, "accounts/register.html", {"errors": errors, "values": values}
    )


@require_http_methods(["GET", "POST"])
def login_view(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect("accounts:account")
    errors: dict[str, str] = {}
    values = {"phone": ""}
    if request.method == "POST":
        values["phone"] = (request.POST.get("phone") or "").strip()
        password = request.POST.get("password") or ""
        candidate = User.objects.filter(phone=values["phone"]).first()
        if candidate is not None and not candidate.is_active:
            errors["phone"] = "账号已被停用，请联系管理员"
        else:
            user = authenticate(request, username=values["phone"], password=password)
            if user is None:
                errors["password"] = "手机号或密码不正确"
            else:
                login(request, user)
                return redirect("accounts:account")
    return render(request, "accounts/login.html", {"errors": errors, "values": values})


@require_http_methods(["POST"])
def logout_view(request: HttpRequest) -> HttpResponse:
    logout(request)
    messages.success(request, "已退出登录")
    return redirect("accounts:home")


def account(request: HttpRequest) -> HttpResponse:
    if not request.user.is_authenticated:
        return redirect_to_login(request.get_full_path(), "/login/")
    token = _current_token(request)
    return render(
        request,
        "accounts/account.html",
        {
            "phone": request.user.phone,
            "nickname": request.user.nickname,
            "joined_at": request.user.date_joined.strftime("%Y-%m-%d %H:%M"),
            "expires_at": token.expires_at.strftime("%Y-%m-%d %H:%M") if token else None,
        },
    )


def _current_token(request: HttpRequest):
    """页面登录用的是会话，不是凭证；这里只为在页面上显示「最近一张凭证的到期时间」。"""

    return request.user.tokens.order_by("-created_at").first()


def _flatten_errors(errors: dict) -> dict[str, str]:  # type: ignore[type-arg]
    flat: dict[str, str] = {}
    for field, items in errors.items():
        if isinstance(items, (list, tuple)) and items:
            flat[field] = str(items[0])
        else:
            flat[field] = str(items)
    return flat


