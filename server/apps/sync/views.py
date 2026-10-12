"""同步接口：本机推送文案与总结稿，管理员在后台浏览。"""

from __future__ import annotations

from typing import Any, ClassVar

from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import MAX_ITEMS_PER_REQUEST, MAX_TEXT_BYTES, CloudDocument, CloudSummary, SyncLog
from .serializers import PushPayload


class SyncPushView(APIView):
    """批量上报：以 `(用户, remote_key)` 幂等；本机时间更旧的不覆盖云端。"""

    permission_classes: ClassVar[list[type]] = [IsAuthenticated]

    def post(self, request: Request) -> Response:
        payload = PushPayload(data=request.data)
        payload.is_valid(raise_exception=True)
        data = payload.validated_data
        total = len(data["documents"]) + len(data["summaries"]) + len(data["deletions"])
        if total == 0:
            return Response({"detail": "没有要同步的内容"}, status=status.HTTP_400_BAD_REQUEST)
        if total > MAX_ITEMS_PER_REQUEST:
            return Response(
                {"detail": f"单次最多同步 {MAX_ITEMS_PER_REQUEST} 条，请分批上报"},
                status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            )
        too_big = _oversized(data)
        if too_big:
            return Response({"detail": too_big}, status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE)

        accepted = {"documents": 0, "summaries": 0, "deletions": 0}
        skipped: list[dict[str, str]] = []
        with transaction.atomic():
            for item in data["documents"]:
                if _upsert_document(request.user, item, skipped):
                    accepted["documents"] += 1
            for item in data["summaries"]:
                if _upsert_summary(request.user, item, skipped):
                    accepted["summaries"] += 1
            for item in data["deletions"]:
                if _mark_deleted(request.user, item):
                    accepted["deletions"] += 1
            SyncLog.objects.create(
                user=request.user,
                action="push",
                status="ok" if not skipped else "partial",
                message=f"接受 {accepted}，跳过 {len(skipped)}",
            )
        return Response(
            {"accepted": accepted, "skipped": skipped, "server_time": timezone.now()}
        )


class SyncListView(APIView):
    """云端文档列表：本机「云端文档」页用它拉取自己名下的内容。"""

    permission_classes: ClassVar[list[type]] = [IsAuthenticated]

    def get(self, request: Request) -> Response:
        limit = min(int(request.query_params.get("limit", 30)), 100)
        documents = CloudDocument.objects.filter(user=request.user).order_by("-updated_at_local")
        items = [
            {
                "remote_key": item.remote_key,
                "title": item.title,
                "platform": item.platform,
                "uploader": item.uploader,
                "word_count": item.word_count,
                "duration_seconds": item.duration_seconds,
                "updated_at": item.updated_at_local,
                "deleted": item.deleted_at is not None,
                "summary_count": item.summaries.filter(deleted_at__isnull=True).count(),
            }
            for item in documents[:limit]
        ]
        return Response({"items": items, "total": documents.count()})


class SyncDetailView(APIView):
    permission_classes: ClassVar[list[type]] = [IsAuthenticated]

    def get(self, request: Request, remote_key: str) -> Response:
        document = CloudDocument.objects.filter(
            user=request.user, remote_key=remote_key
        ).first()
        if document is None:
            return Response({"detail": "云端没有这条文案"}, status=status.HTTP_404_NOT_FOUND)
        summaries = [
            {
                "remote_key": item.remote_key,
                "title": item.title,
                "doc_type": item.doc_type,
                "content_html": item.content_html,
                "content_markdown": item.content_markdown,
                "updated_at": item.updated_at_local,
            }
            for item in document.summaries.filter(deleted_at__isnull=True).order_by(
                "-updated_at_local"
            )
        ]
        return Response(
            {
                "remote_key": document.remote_key,
                "title": document.title,
                "platform": document.platform,
                "body_text": document.body_text,
                "word_count": document.word_count,
                "updated_at": document.updated_at_local,
                "summaries": summaries,
            }
        )


def _oversized(data: dict[str, Any]) -> str | None:
    for item in data["documents"]:
        if len(item.get("body_text", "").encode("utf-8")) > MAX_TEXT_BYTES:
            return f"文案《{item['title']}》超过 2MB，暂不同步"
    for item in data["summaries"]:
        if len(item.get("content_html", "").encode("utf-8")) > MAX_TEXT_BYTES:
            return f"总结稿《{item['title']}》超过 2MB，暂不同步"
    return None


def _upsert_document(user, item: dict[str, Any], skipped: list[dict[str, str]]) -> bool:
    existing = CloudDocument.objects.filter(user=user, remote_key=item["remote_key"]).first()
    if existing is not None and existing.updated_at_local > item["updated_at"]:
        # 云端这份更新（例如用户在另一台机器上改过），拒绝旧版本以免回退
        skipped.append(
            {"kind": "document", "remote_key": item["remote_key"], "reason": "云端版本更新"}
        )
        return False
    CloudDocument.objects.update_or_create(
        user=user,
        remote_key=item["remote_key"],
        defaults={
            "title": item["title"],
            "platform": item.get("platform", ""),
            "source_type": item.get("source_type", ""),
            "source_value": item.get("source_value", ""),
            "uploader": item.get("uploader", ""),
            "duration_seconds": item.get("duration_seconds"),
            "word_count": item.get("word_count", 0),
            "has_cover": item.get("has_cover", False),
            "body_text": item.get("body_text", ""),
            "created_at_local": item["created_at"],
            "updated_at_local": item["updated_at"],
            "deleted_at": None,
        },
    )
    return True


def _upsert_summary(user, item: dict[str, Any], skipped: list[dict[str, str]]) -> bool:
    document = CloudDocument.objects.filter(
        user=user, remote_key=item["document_key"]
    ).first()
    if document is None:
        skipped.append(
            {
                "kind": "summary",
                "remote_key": item["remote_key"],
                "reason": "对应的文案还没同步上来",
            }
        )
        return False
    existing = CloudSummary.objects.filter(user=user, remote_key=item["remote_key"]).first()
    if existing is not None and existing.updated_at_local > item["updated_at"]:
        skipped.append(
            {"kind": "summary", "remote_key": item["remote_key"], "reason": "云端版本更新"}
        )
        return False
    CloudSummary.objects.update_or_create(
        user=user,
        remote_key=item["remote_key"],
        defaults={
            "cloud_document": document,
            "title": item["title"],
            "doc_type": item.get("doc_type", ""),
            "options": item.get("options") or {},
            "content_html": item.get("content_html", ""),
            "content_markdown": item.get("content_markdown", ""),
            "model": item.get("model", ""),
            "prompt_tokens": item.get("prompt_tokens", 0),
            "completion_tokens": item.get("completion_tokens", 0),
            "duration_seconds": item.get("duration_seconds", 0.0),
            "created_at_local": item["created_at"],
            "updated_at_local": item["updated_at"],
            "deleted_at": None,
        },
    )
    return True


def _mark_deleted(user, item: dict[str, Any]) -> bool:
    model = CloudDocument if item["kind"] == "document" else CloudSummary
    updated = model.objects.filter(user=user, remote_key=item["remote_key"]).update(
        deleted_at=timezone.now()
    )
    return bool(updated)

