"""本地 Django 后台读取 Supabase 的表。

这些表由 `supabase/migrations/0001_init.sql` 创建，Django 只做管理界面，
不负责建表（managed=False），避免两套 schema 互相覆盖。
"""

from __future__ import annotations

from django.db import models

from apps.accounts.models import QuotaMode, ResetState


class CloudProfile(models.Model):
    id = models.UUIDField(primary_key=True)
    phone = models.CharField("手机号 / 账号", max_length=64, unique=True)
    nickname = models.CharField("昵称", max_length=80, blank=True, default="")
    is_active = models.BooleanField("启用", default=True)
    quota_mode = models.CharField(
        "开放方式", max_length=16, choices=QuotaMode.choices, default=QuotaMode.NONE
    )
    quota_minutes = models.PositiveIntegerField("额度（分钟）", default=0)
    used_minutes = models.FloatField("已用（分钟）", default=0.0)
    reset_state = models.CharField(
        "重置申请", max_length=16, choices=ResetState.choices, default=ResetState.NONE
    )
    reset_requested_at = models.DateTimeField("申请时间", null=True, blank=True)
    created_at = models.DateTimeField("注册时间")
    updated_at = models.DateTimeField("更新时间")

    class Meta:
        managed = False
        db_table = "profiles"
        ordering = ("-created_at",)
        verbose_name = "用户（Supabase）"
        verbose_name_plural = "用户（Supabase）"

    def __str__(self) -> str:
        return self.nickname or self.phone

    @property
    def remaining_minutes(self) -> float | None:
        if self.quota_mode == QuotaMode.UNLIMITED:
            return None
        if self.quota_mode != QuotaMode.LIMITED:
            return 0.0
        return max(self.quota_minutes - self.used_minutes, 0.0)

    @property
    def quota_state(self) -> str:
        if self.quota_mode == QuotaMode.UNLIMITED:
            return "无限开放"
        if self.quota_mode == QuotaMode.LIMITED:
            return f"剩 {self.remaining_minutes or 0:.1f} / {self.quota_minutes} 分钟"
        return "未开放"


class CloudDocument(models.Model):
    id = models.UUIDField(primary_key=True)
    user = models.ForeignKey(
        CloudProfile,
        db_column="user_id",
        to_field="id",
        on_delete=models.DO_NOTHING,
        related_name="documents",
    )
    remote_key = models.CharField("本机 id", max_length=64)
    title = models.CharField("标题", max_length=300, default="")
    platform = models.CharField("平台", max_length=32, default="")
    source_type = models.CharField("来源类型", max_length=16, default="")
    source_value = models.TextField("来源", default="")
    uploader = models.CharField("作者", max_length=200, default="")
    duration_seconds = models.FloatField("时长（秒）", null=True, blank=True)
    word_count = models.IntegerField("字数", default=0)
    has_cover = models.BooleanField("本机有封面", default=False)
    body_text = models.TextField("文案正文", default="")
    created_at_local = models.DateTimeField("本机创建时间")
    updated_at_local = models.DateTimeField("本机修改时间")
    synced_at = models.DateTimeField("同步时间")
    deleted_at = models.DateTimeField("本机已删除", null=True, blank=True)

    class Meta:
        managed = False
        db_table = "cloud_documents"
        ordering = ("-updated_at_local",)
        verbose_name = "文案（云端副本）"
        verbose_name_plural = "文案（云端副本）"

    def __str__(self) -> str:
        return self.title


class CloudSummary(models.Model):
    id = models.UUIDField(primary_key=True)
    user = models.ForeignKey(
        CloudProfile,
        db_column="user_id",
        to_field="id",
        on_delete=models.DO_NOTHING,
        related_name="summaries",
    )
    document = models.ForeignKey(
        CloudDocument,
        db_column="document_id",
        to_field="id",
        on_delete=models.DO_NOTHING,
        related_name="summaries",
    )
    remote_key = models.CharField("本机 id", max_length=64)
    title = models.CharField("标题", max_length=300, default="")
    doc_type = models.CharField("文档类型", max_length=64, default="")
    options = models.JSONField("选项快照", default=dict)
    content_html = models.TextField("正文 HTML", default="")
    content_markdown = models.TextField("正文 Markdown", default="")
    model = models.CharField("模型", max_length=64, default="")
    prompt_tokens = models.IntegerField("输入 token", default=0)
    completion_tokens = models.IntegerField("输出 token", default=0)
    duration_seconds = models.FloatField("生成耗时（秒）", default=0.0)
    created_at_local = models.DateTimeField("本机创建时间")
    updated_at_local = models.DateTimeField("本机修改时间")
    synced_at = models.DateTimeField("同步时间")
    deleted_at = models.DateTimeField("本机已删除", null=True, blank=True)

    class Meta:
        managed = False
        db_table = "cloud_summaries"
        ordering = ("-updated_at_local",)
        verbose_name = "总结文档（云端副本）"
        verbose_name_plural = "总结文档（云端副本）"

    def __str__(self) -> str:
        return self.title


class SyncLog(models.Model):
    id = models.BigAutoField(primary_key=True)
    user = models.ForeignKey(
        CloudProfile,
        db_column="user_id",
        to_field="id",
        on_delete=models.DO_NOTHING,
        related_name="sync_logs",
    )
    action = models.CharField("动作", max_length=32, default="")
    remote_key = models.CharField("本机 id", max_length=64, blank=True, default="")
    status = models.CharField("结果", max_length=16, default="")
    message = models.CharField("说明", max_length=300, blank=True, default="")
    created_at = models.DateTimeField("时间")

    class Meta:
        managed = False
        db_table = "sync_logs"
        ordering = ("-created_at",)
        verbose_name = "同步记录"
        verbose_name_plural = "同步记录"

    def __str__(self) -> str:
        return f"{self.action} · {self.status}"
