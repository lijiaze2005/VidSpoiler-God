"""Supabase 云端用户与数据的管理后台。"""

from __future__ import annotations

from django.contrib import admin, messages
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils import timezone

from apps.accounts.models import DEFAULT_RESET_PASSWORD, QuotaMode, ResetState

from .models import CloudDocument, CloudProfile, CloudSummary, SyncLog
from .supabase_admin import SupabaseAdminClient, SupabaseAdminError


@admin.register(CloudProfile)
class CloudProfileAdmin(admin.ModelAdmin):
    list_display = (
        "phone",
        "nickname",
        "is_active",
        "quota_state",
        "quota_mode",
        "quota_minutes",
        "used_minutes",
        "reset_state",
        "created_at",
    )
    list_filter = ("is_active", "quota_mode", "reset_state")
    search_fields = ("phone", "nickname")
    ordering = ("-reset_requested_at", "-created_at")
    readonly_fields = ("id", "created_at", "updated_at", "reset_requested_at", "reset_state")
    list_editable = ("quota_mode", "quota_minutes")
    fieldsets = (
        (None, {"fields": ("id", "phone", "nickname")}),
        ("账号状态", {"fields": ("is_active",)}),
        ("额度", {"fields": ("quota_mode", "quota_minutes", "used_minutes")}),
        ("忘记密码", {"fields": ("reset_state", "reset_requested_at")}),
        ("时间", {"fields": ("created_at", "updated_at")}),
    )
    actions = (
        "open_unlimited",
        "set_limited_60",
        "close_quota",
        "reset_usage",
        "ban_users",
        "unban_users",
        "reset_password",
        "revoke_sessions",
    )

    def has_add_permission(self, request: HttpRequest) -> bool:
        # 用户必须先在 Supabase Auth 注册；直接插 profiles 会造成没有登录账号的孤儿行
        return False

    def has_delete_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    @admin.display(description="额度")
    def quota_state(self, profile: CloudProfile) -> str:
        return profile.quota_state

    def _client(self, request: HttpRequest) -> SupabaseAdminClient | None:
        try:
            return SupabaseAdminClient.from_settings()
        except SupabaseAdminError as exc:
            self.message_user(request, str(exc), level=messages.ERROR)
            return None

    @admin.action(description="开通：无限开放")
    def open_unlimited(self, request: HttpRequest, queryset: QuerySet[CloudProfile]) -> None:
        count = queryset.update(quota_mode=QuotaMode.UNLIMITED)
        self.message_user(request, f"已把 {count} 个账号设为无限开放")

    @admin.action(description="设为有限额度：60 分钟")
    def set_limited_60(self, request: HttpRequest, queryset: QuerySet[CloudProfile]) -> None:
        count = queryset.update(quota_mode=QuotaMode.LIMITED, quota_minutes=60)
        self.message_user(request, f"已把 {count} 个账号设为 60 分钟额度")

    @admin.action(description="关闭额度（不能转写）")
    def close_quota(self, request: HttpRequest, queryset: QuerySet[CloudProfile]) -> None:
        count = queryset.update(quota_mode=QuotaMode.NONE)
        self.message_user(request, f"已关闭 {count} 个账号的额度")

    @admin.action(description="清零已用时长")
    def reset_usage(self, request: HttpRequest, queryset: QuerySet[CloudProfile]) -> None:
        count = queryset.update(used_minutes=0)
        self.message_user(request, f"已把 {count} 个账号的已用时长清零")

    @admin.action(description="封禁选中账号（同时禁止云端读写）")
    def ban_users(self, request: HttpRequest, queryset: QuerySet[CloudProfile]) -> None:
        client = self._client(request)
        if client is None:
            return
        count = 0
        for profile in queryset:
            try:
                client.ban_user(str(profile.id))
            except SupabaseAdminError as exc:
                self.message_user(
                    request, f"{profile.phone} 封禁失败：{exc}", level=messages.ERROR
                )
                continue
            profile.is_active = False
            profile.save(update_fields=["is_active"])
            count += 1
        self.message_user(request, f"已封禁 {count} 个账号")

    @admin.action(description="解封选中账号")
    def unban_users(self, request: HttpRequest, queryset: QuerySet[CloudProfile]) -> None:
        client = self._client(request)
        if client is None:
            return
        count = 0
        for profile in queryset:
            try:
                client.unban_user(str(profile.id))
            except SupabaseAdminError as exc:
                self.message_user(
                    request, f"{profile.phone} 解封失败：{exc}", level=messages.ERROR
                )
                continue
            profile.is_active = True
            profile.save(update_fields=["is_active"])
            count += 1
        self.message_user(request, f"已解封 {count} 个账号")

    @admin.action(description="重置密码（初始密码，用户登录后自行修改）")
    def reset_password(self, request: HttpRequest, queryset: QuerySet[CloudProfile]) -> None:
        client = self._client(request)
        if client is None:
            return
        count = 0
        for profile in queryset:
            try:
                client.reset_password(str(profile.id), DEFAULT_RESET_PASSWORD)
            except SupabaseAdminError as exc:
                self.message_user(
                    request, f"{profile.phone} 重置失败：{exc}", level=messages.ERROR
                )
                continue
            try:
                client.sign_out_user(str(profile.id))
            except SupabaseAdminError:
                # 密码已经改成功；吊销会话失败不该把这次重置报成失败
                pass
            profile.reset_state = ResetState.DONE
            profile.reset_requested_at = timezone.now()
            profile.save(update_fields=["reset_state", "reset_requested_at"])
            count += 1
        self.message_user(
            request,
            f"已重置 {count} 个账号的密码为 {DEFAULT_RESET_PASSWORD}；"
            "用户下次登录后应立即修改",
        )

    @admin.action(description="强制下线（吊销刷新会话）")
    def revoke_sessions(self, request: HttpRequest, queryset: QuerySet[CloudProfile]) -> None:
        client = self._client(request)
        if client is None:
            return
        count = 0
        for profile in queryset:
            try:
                client.sign_out_user(str(profile.id))
            except SupabaseAdminError as exc:
                self.message_user(
                    request, f"{profile.phone} 下线失败：{exc}", level=messages.ERROR
                )
                continue
            count += 1
        self.message_user(request, f"已让 {count} 个账号退出登录")


@admin.register(CloudDocument)
class CloudDocumentAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "user",
        "platform",
        "word_count",
        "updated_at_local",
        "deleted_at",
    )
    list_filter = ("platform",)
    search_fields = ("title", "body_text", "user__phone")
    readonly_fields = (
        "id",
        "user",
        "remote_key",
        "created_at_local",
        "updated_at_local",
        "synced_at",
    )
    date_hierarchy = "updated_at_local"

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False


@admin.register(CloudSummary)
class CloudSummaryAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "user",
        "doc_type",
        "prompt_tokens",
        "completion_tokens",
        "updated_at_local",
        "deleted_at",
    )
    list_filter = ("doc_type",)
    search_fields = ("title", "content_markdown", "user__phone")
    readonly_fields = (
        "id",
        "user",
        "document",
        "remote_key",
        "created_at_local",
        "updated_at_local",
        "synced_at",
    )
    date_hierarchy = "updated_at_local"

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False


@admin.register(SyncLog)
class SyncLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "action", "status", "message")
    list_filter = ("action", "status")
    search_fields = ("user__phone", "message")
    date_hierarchy = "created_at"
    readonly_fields = ("user", "action", "remote_key", "status", "message", "created_at")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False
