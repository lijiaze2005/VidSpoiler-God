"""管理员后台：额度（转写门）、封禁、重置密码、看凭证、吊销凭证。"""

from __future__ import annotations

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils import timezone

from .forms import UserChangeForm, UserCreationForm
from .models import DEFAULT_RESET_PASSWORD, AuthToken, QuotaMode, ResetState, User
from .tokens import revoke_all


@admin.register(User)
class UserAdmin(admin.ModelAdmin):
    form = UserChangeForm
    add_form = UserCreationForm
    list_display = (
        "phone",
        "nickname",
        "is_active",
        "is_staff",
        "quota_state",
        "reset_state",
        "date_joined",
        "last_login",
    )
    list_filter = ("is_active", "is_staff", "quota_mode", "reset_state")
    search_fields = ("phone", "nickname")
    readonly_fields = ("last_login", "date_joined", "reset_requested_at", "reset_state")
    fieldsets = (
        (None, {"fields": ("phone", "password")}),
        ("资料", {"fields": ("nickname",)}),
        ("权限", {"fields": ("is_active", "is_staff", "is_superuser", "groups", "user_permissions")}),
        # 付费门：按账号开额度（有限/无限）。未开放就转写不了，和管理员后台的封禁是两件事。
        ("额度（转写门）", {"fields": ("quota_mode", "quota_minutes", "used_minutes")}),
        # 忘记密码：用户申请了会显示「等待管理员重置」，用下面的动作重置后变成「管理员已重置」
        ("忘记密码", {"fields": ("reset_state", "reset_requested_at")}),
        ("时间", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (None, {"classes": ("wide",), "fields": ("phone", "nickname", "password1", "password2")}),
    )
    actions = (
        "open_unlimited",
        "close_quota",
        "reset_usage",
        "ban_users",
        "unban_users",
        "reset_password",
        "revoke_tokens",
    )
    # 「等待管理员重置」的账号排在最前面，方便一眼看到谁在等
    ordering = ("-reset_requested_at", "-date_joined")

    @admin.display(description="额度")
    def quota_state(self, user: User) -> str:
        if user.unlimited:
            return "无限开放" if user.quota_mode == QuotaMode.UNLIMITED else "无限（管理员）"
        if user.quota_mode == QuotaMode.LIMITED:
            left = user.remaining_minutes or 0.0
            return f"剩 {left:.1f} / {user.quota_minutes} 分钟"
        return "未开放"

    @admin.action(description="开通：无限开放")
    def open_unlimited(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        count = queryset.update(quota_mode=QuotaMode.UNLIMITED)
        self.message_user(request, f"已把 {count} 个账号设为无限开放")

    @admin.action(description="关闭：改回未开放（不能转写）")
    def close_quota(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        count = queryset.update(quota_mode=QuotaMode.NONE)
        self.message_user(request, f"已关闭 {count} 个账号的额度")

    @admin.action(description="清零已用时长（额度重新可用）")
    def reset_usage(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        count = queryset.update(used_minutes=0.0)
        self.message_user(request, f"已把 {count} 个账号的已用时长清零")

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

    @admin.action(description="重置密码（设为初始密码，用户登录后自行修改）")
    def reset_password(self, request: HttpRequest, queryset: QuerySet[User]) -> None:
        count = 0
        for user in queryset:
            user.set_password(DEFAULT_RESET_PASSWORD)
            # 状态置成「已重置」：用户回登录页点「联系管理员重置密码」就能看到提示
            user.reset_state = ResetState.DONE
            user.reset_requested_at = timezone.now()
            user.save(update_fields=["password", "reset_state", "reset_requested_at"])
            revoke_all(user)
            count += 1
        # 初始密码是固定的，用户点一下「联系管理员重置密码」就能在界面上看到，不必由管理员转述
        self.message_user(
            request,
            f"已把 {count} 个账号的密码重置为初始密码；"
            "用户在登录页点「联系管理员重置密码」可以看到它，并需要自行改成新密码"
            "（旧登录凭证已全部吊销）",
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

