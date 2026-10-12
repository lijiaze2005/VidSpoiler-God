"""管理员后台：封禁、重置密码、看凭证、吊销凭证。"""

from __future__ import annotations

import secrets

from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils import timezone

from .forms import UserChangeForm, UserCreationForm
from .models import AuthToken, User
from .tokens import revoke_all


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    ordering = ("-date_joined",)
    list_display = ("phone", "nickname", "is_active", "is_staff", "date_joined", "last_login")
    list_filter = ("is_active", "is_staff")
    search_fields = ("phone", "nickname")
    readonly_fields = ("last_login", "date_joined")
    fieldsets = (
        (None, {"fields": ("phone", "password")}),
        ("资料", {"fields": ("nickname",)}),
        ("权限", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        ("时间", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("phone", "nickname", "password1", "password2")}),
    )
    actions = ("ban_users", "unban_users", "reset_password", "revoke_tokens")

    @admin.action(description="封禁选中账号（同时吊销登录凭证）")
    def ban_users(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        count = 0
        for user in queryset:
            if not user.is_active:
                continue
            user.is_active = False
            user.save(update_fields=["is_active"])
            revoke_all(user)
            count += 1
        self.message_user(request, f"已封禁 {count} 个账号，其登录凭证已全部吊销")

    @admin.action(description="解封选中账号")
    def unban_users(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        count = queryset.filter(is_active=False).update(is_active=True)
        self.message_user(request, f"已解封 {count} 个账号，用户可重新登录")

    @admin.action(description="重置密码（生成一次性临时密码）")
    def reset_password(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        lines: list[str] = []
        for user in queryset:
            raw = secrets.token_urlsafe(9)
            user.set_password(raw)
            user.save(update_fields=["password"])
            revoke_all(user)
            lines.append(f"{user.phone} → {raw}")
        # 临时密码只显示这一次：没有短信与邮箱，只能由管理员线下告知用户
        messages.warning(
            request,
            "临时密码（只显示这一次，请立即线下告知用户）：" + "；".join(lines),
        )

    @admin.action(description="吊销全部登录凭证（强制重新登录）")
    def revoke_tokens(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        total = sum(revoke_all(user) for user in queryset)
        self.message_user(request, f"已吊销 {total} 张登录凭证")


@admin.register(AuthToken)
class AuthTokenAdmin(admin.ModelAdmin):
    list_display = ("user", "created_at", "expires_at", "last_seen_at", "state")
    list_filter = ("revoked_at",)
    search_fields = ("user__phone",)
    readonly_fields = (
        "key_hash",
        "user",
        "created_at",
        "expires_at",
        "last_seen_at",
        "device_label",
    )
    actions = ("revoke_selected",)

    @admin.display(description="状态")
    def state(self, token: AuthToken) -> str:
        if token.revoked_at:
            return "已吊销"
        return "有效" if token.expires_at > timezone.now() else "已过期"

    @admin.action(description="吊销选中的登录凭证")
    def revoke_selected(self, request: HttpRequest, queryset: QuerySet[AuthToken]) -> None:
        count = queryset.filter(revoked_at__isnull=True).update(revoked_at=timezone.now())
        self.message_user(request, f"已吊销 {count} 张凭证")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

