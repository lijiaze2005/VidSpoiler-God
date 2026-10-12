from __future__ import annotations

from rest_framework import serializers


class DocumentPayload(serializers.Serializer):
    remote_key = serializers.CharField(max_length=64)
    title = serializers.CharField(max_length=300)
    platform = serializers.CharField(max_length=32, required=False, allow_blank=True, default="")
    source_type = serializers.CharField(
        max_length=16, required=False, allow_blank=True, default=""
    )
    source_value = serializers.CharField(
        required=False, allow_blank=True, default="", max_length=4000
    )
    uploader = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=""
    )
    duration_seconds = serializers.FloatField(required=False, allow_null=True, default=None)
    word_count = serializers.IntegerField(required=False, default=0, min_value=0)
    has_cover = serializers.BooleanField(required=False, default=False)
    body_text = serializers.CharField(required=False, allow_blank=True, default="")
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()


class SummaryPayload(serializers.Serializer):
    remote_key = serializers.CharField(max_length=64)
    document_key = serializers.CharField(max_length=64)
    title = serializers.CharField(max_length=300)
    doc_type = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    options = serializers.JSONField(required=False, default=dict)
    content_html = serializers.CharField(required=False, allow_blank=True, default="")
    content_markdown = serializers.CharField(required=False, allow_blank=True, default="")
    model = serializers.CharField(max_length=64, required=False, allow_blank=True, default="")
    prompt_tokens = serializers.IntegerField(required=False, default=0, min_value=0)
    completion_tokens = serializers.IntegerField(required=False, default=0, min_value=0)
    duration_seconds = serializers.FloatField(required=False, default=0.0)
    created_at = serializers.DateTimeField()
    updated_at = serializers.DateTimeField()


class DeletionPayload(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["document", "summary"])
    remote_key = serializers.CharField(max_length=64)


class PushPayload(serializers.Serializer):
    documents = DocumentPayload(many=True, required=False, default=list)
    summaries = SummaryPayload(many=True, required=False, default=list)
    deletions = DeletionPayload(many=True, required=False, default=list)

