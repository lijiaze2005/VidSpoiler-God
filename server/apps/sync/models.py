"""云端副本：用户本机产生的文案与总结稿，同步上来一份。

两份都不存音视频、Cookie、封面图与导出文件——只有文字与元信息。
删除不走物理删除：打 `deleted_at` 标记，管理员仍可查（避免删了违规内容就查无对证）。
"""

from __future__ import annotations

from typing import ClassVar

from django.conf import settings as django_settings
from django.db import models

MAX_TEXT_BYTES = 2 * 1024 * 1024
MAX_ITEMS_PER_REQUEST = 50


class CloudDocument(models.Model):
    """文案的云端副本；`remote_key` 就是本机那条文案的 id，幂等靠它。"""

    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cloud_documents"
    )
    remote_key = models.CharField("本机 id", max_length=64)
    title = models.CharField("标题", max_length=300)
    platform = models.CharField("平台", max_length=32, blank=True)
    source_type = models.CharField("来源类型", max_length=16, blank=True)
    source_value = models.TextField("来源", blank=True)
    uploader = models.CharField("作者", max_length=200, blank=True)
    duration_seconds = models.FloatField("时长（秒）", null=True, blank=True)
    word_count = models.IntegerField("字数", default=0)
    has_cover = models.BooleanField("本机有封面", default=False)
    body_text = models.TextField("文案正文", blank=True)
    created_at_local = models.DateTimeField("本机创建时间")
    updated_at_local = models.DateTimeField("本机修改时间")
    synced_at = models.DateTimeField("同步时间", auto_now=True)
    deleted_at = models.DateTimeField("本机已删除", null=True, blank=True)

    class Meta:
        verbose_name = "文案（云端副本）"
        verbose_name_plural = "文案（云端副本）"
        ordering = ("-updated_at_local",)
        constraints: ClassVar[list[models.UniqueConstraint]] = [
            models.UniqueConstraint(
                fields=["user", "remote_key"], name="uniq_cloud_document_per_user"
            )
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["user", "-updated_at_local"])
        ]

    def __str__(self) -> str:
        return self.title


class CloudSummary(models.Model):
    """总结稿的云端副本。"""

    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="cloud_summaries"
    )
    cloud_document = models.ForeignKey(
        CloudDocument, on_delete=models.CASCADE, related_name="summaries"
    )
    remote_key = models.CharField("本机 id", max_length=64)
    title = models.CharField("标题", max_length=300)
    doc_type = models.CharField("文档类型", max_length=64, blank=True)
    options = models.JSONField("选项快照", default=dict)
    content_html = models.TextField("正文 HTML", blank=True)
    content_markdown = models.TextField("正文 Markdown", blank=True)
    model = models.CharField("模型", max_length=64, blank=True)
    prompt_tokens = models.IntegerField("输入 token", default=0)
    completion_tokens = models.IntegerField("输出 token", default=0)
    duration_seconds = models.FloatField("生成耗时（秒）", default=0.0)
    created_at_local = models.DateTimeField("本机创建时间")
    updated_at_local = models.DateTimeField("本机修改时间")
    synced_at = models.DateTimeField("同步时间", auto_now=True)
    deleted_at = models.DateTimeField("本机已删除", null=True, blank=True)

    class Meta:
        verbose_name = "总结文档（云端副本）"
        verbose_name_plural = "总结文档（云端副本）"
        ordering = ("-updated_at_local",)
        constraints: ClassVar[list[models.UniqueConstraint]] = [
            models.UniqueConstraint(
                fields=["user", "remote_key"], name="uniq_cloud_summary_per_user"
            )
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["user", "-updated_at_local"])
        ]

    def __str__(self) -> str:
        return self.title


class SyncLog(models.Model):
    """同步流水，出问题时管理员在后台能看到原因。"""

    user = models.ForeignKey(
        django_settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="sync_logs"
    )
    action = models.CharField("动作", max_length=32)
    remote_key = models.CharField("本机 id", max_length=64, blank=True)
    status = models.CharField("结果", max_length=16)
    message = models.CharField("说明", max_length=300, blank=True)
    created_at = models.DateTimeField("时间", auto_now_add=True)

    class Meta:
        verbose_name = "同步记录"
        verbose_name_plural = "同步记录"
        ordering = ("-created_at",)

