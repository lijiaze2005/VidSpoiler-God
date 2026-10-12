"""后台浏览用户同步上来的文案与总结稿。"""

from __future__ import annotations

from django.contrib import admin
from django.db.models import QuerySet
from django.http import HttpRequest
from django.utils import timezone

from .models import CloudDocument, CloudSummary, SyncLog


@admin.register(CloudDocument)
class CloudDocumentAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "user",
        "platform",
        "word_count",
        "duration_label",
        "summary_count",
        "updated_at_local",
        "deleted_at",
    )
    list_filter = ("platform", "source_type", "deleted_at")
    search_fields = ("title", "user__phone", "uploader", "body_text")
    date_hierarchy = "updated_at_local"
    readonly_fields = (
        "user",
        "remote_key",
        "created_at_local",
        "updated_at_local",
        "synced_at",
        "duration_seconds",
        "word_count",
        "has_cover",
    )
    actions = ("soft_delete", "restore")

    @admin.display(description="时长")
    def duration_label(self, item: CloudDocument) -> str:
        if not item.duration_seconds:
            return "—"
        return f"{item.duration_seconds / 60:.1f} 分钟"

    @admin.display(description="总结稿")
    def summary_count(self, item: CloudDocument) -> int:
        return item.summaries.filter(deleted_at__isnull=True).count()

    @admin.action(description="标记为已删除（云端不再展示，仍可查）")
    def soft_delete(self, request: HttpRequest, queryset: QuerySet[CloudDocument]) -> None:
        count = queryset.filter(deleted_at__isnull=True).update(deleted_at=timezone.now())
        self.message_user(request, f"已标记删除 {count} 条文案")

    @admin.action(description="恢复")
    def restore(self, request: HttpRequest, queryset: QuerySet[CloudDocument]) -> None:
        count = queryset.filter(deleted_at__isnull=False).update(deleted_at=None)
        self.message_user(request, f"已恢复 {count} 条文案")


@admin.register(CloudSummary)
class CloudSummaryAdmin(admin.ModelAdmin):
    list_display = (
        "title",
        "user",
        "doc_type",
        "model",
        "token_label",
        "duration_seconds",
        "updated_at_local",
        "deleted_at",
    )
    list_filter = ("doc_type", "model", "deleted_at")
    search_fields = ("title", "user__phone", "content_markdown")
    date_hierarchy = "updated_at_local"
    readonly_fields = (
        "user",
        "cloud_document",
        "remote_key",
        "options",
        "prompt_tokens",
        "completion_tokens",
        "created_at_local",
        "updated_at_local",
        "synced_at",
    )
    actions = ("soft_delete",)

    @admin.display(description="用量")
    def token_label(self, item: CloudSummary) -> str:
        return f"{item.prompt_tokens} / {item.completion_tokens}"

    @admin.action(description="标记为已删除")
    def soft_delete(self, request: HttpRequest, queryset: QuerySet[CloudSummary]) -> None:
        count = queryset.filter(deleted_at__isnull=True).update(deleted_at=timezone.now())
        self.message_user(request, f"已标记删除 {count} 份总结稿")


@admin.register(SyncLog)
class SyncLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "user", "action", "status", "message")
    list_filter = ("action", "status")
    search_fields = ("user__phone", "message")
    readonly_fields = ("user", "action", "remote_key", "status", "message", "created_at")

    def has_add_permission(self, request: HttpRequest) -> bool:
        return False

