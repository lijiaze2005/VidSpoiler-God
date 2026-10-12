from __future__ import annotations

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User
from apps.accounts.tokens import issue_token
from apps.sync.models import CloudDocument, CloudSummary

PHONE = "13800000041"
PASSWORD = "Workbench-2026"
DOC_KEY = "doc-local-1"
SUMMARY_KEY = "summary-local-1"


@pytest.fixture
def auth_client(db):
    user = User.objects.create_user(phone=PHONE, password=PASSWORD)
    raw, _ = issue_token(user)
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {raw}")
    return client, user


def document_payload(**overrides):
    payload = {
        "remote_key": DOC_KEY,
        "title": "示例视频",
        "platform": "bilibili",
        "source_type": "url",
        "source_value": "https://example.com/v/1",
        "uploader": "某UP主",
        "duration_seconds": 600.0,
        "word_count": 1234,
        "has_cover": True,
        "body_text": "这是一段文案正文。",
        "created_at": "2026-10-12T08:00:00Z",
        "updated_at": "2026-10-12T08:10:00Z",
    }
    payload.update(overrides)
    return payload


def summary_payload(**overrides):
    payload = {
        "remote_key": SUMMARY_KEY,
        "document_key": DOC_KEY,
        "title": "示例视频 · 通用视频摘要",
        "doc_type": "general",
        "options": {"doc_type": "general"},
        "content_html": "<h2>一句话摘要</h2><p>内容</p>",
        "content_markdown": "## 一句话摘要\n内容",
        "model": "deepseek-chat",
        "prompt_tokens": 1000,
        "completion_tokens": 200,
        "duration_seconds": 12.5,
        "created_at": "2026-10-12T08:11:00Z",
        "updated_at": "2026-10-12T08:11:00Z",
    }
    payload.update(overrides)
    return payload


def push(client, **payload):
    return client.post("/api/v1/sync/documents", payload, format="json")


@pytest.mark.django_db
def test_push_requires_token():
    response = APIClient().post(
        "/api/v1/sync/documents", {"documents": [document_payload()]}, format="json"
    )
    assert response.status_code == 401


@pytest.mark.django_db
def test_push_creates_document_and_summary(auth_client):
    client, user = auth_client
    response = push(
        client, documents=[document_payload()], summaries=[summary_payload()]
    )
    assert response.status_code == 200
    assert response.json()["accepted"] == {"documents": 1, "summaries": 1, "deletions": 0}

    document = CloudDocument.objects.get(user=user, remote_key=DOC_KEY)
    assert document.title == "示例视频"
    assert document.word_count == 1234
    summary = CloudSummary.objects.get(user=user, remote_key=SUMMARY_KEY)
    assert summary.cloud_document_id == document.id
    assert summary.prompt_tokens == 1000


@pytest.mark.django_db
def test_push_is_idempotent(auth_client):
    client, user = auth_client
    push(client, documents=[document_payload()])
    push(client, documents=[document_payload(title="改过的标题")])
    assert CloudDocument.objects.filter(user=user).count() == 1
    assert CloudDocument.objects.get(user=user).title == "改过的标题"


@pytest.mark.django_db
def test_older_version_is_skipped(auth_client):
    client, user = auth_client
    push(client, documents=[document_payload(title="新的标题")])
    response = push(
        client,
        documents=[document_payload(title="旧标题", updated_at="2026-10-12T07:00:00Z")],
    )
    assert response.json()["accepted"]["documents"] == 0
    assert response.json()["skipped"][0]["reason"] == "云端版本更新"
    assert CloudDocument.objects.get(user=user).title == "新的标题"


@pytest.mark.django_db
def test_summary_without_document_is_skipped(auth_client):
    client, _ = auth_client
    response = push(client, summaries=[summary_payload(document_key="missing")])
    assert response.json()["accepted"]["summaries"] == 0
    assert "文案还没同步" in response.json()["skipped"][0]["reason"]
    assert CloudSummary.objects.count() == 0


@pytest.mark.django_db
def test_deletion_marks_soft_delete(auth_client):
    client, user = auth_client
    push(client, documents=[document_payload()], summaries=[summary_payload()])
    response = push(
        client,
        deletions=[
            {"kind": "summary", "remote_key": SUMMARY_KEY},
            {"kind": "document", "remote_key": DOC_KEY},
        ],
    )
    assert response.json()["accepted"]["deletions"] == 2
    assert CloudDocument.objects.get(user=user).deleted_at is not None
    assert CloudSummary.objects.get(user=user).deleted_at is not None
    # 软删不物理删除：后台仍可查
    assert CloudDocument.objects.count() == 1


@pytest.mark.django_db
def test_oversized_payload_is_rejected(auth_client):
    client, _user = auth_client
    response = push(client, documents=[document_payload(body_text="字" * (2 * 1024 * 1024))])
    assert response.status_code == 413
    assert "2MB" in response.json()["detail"]


@pytest.mark.django_db
def test_list_and_detail_are_scoped_to_user(auth_client):
    client, _ = auth_client
    push(client, documents=[document_payload()], summaries=[summary_payload()])

    listing = client.get("/api/v1/sync/documents/list").json()
    assert listing["total"] == 1
    assert listing["items"][0]["summary_count"] == 1

    detail = client.get(f"/api/v1/sync/documents/{DOC_KEY}").json()
    assert detail["body_text"].startswith("这是一段")
    assert detail["summaries"][0]["doc_type"] == "general"

    # 另一个用户看不到别人的数据
    other = User.objects.create_user(phone="13800000042", password=PASSWORD)
    other_raw, _ = issue_token(other)
    other_client = APIClient()
    other_client.credentials(HTTP_AUTHORIZATION=f"Bearer {other_raw}")
    assert other_client.get("/api/v1/sync/documents/list").json()["total"] == 0
    assert other_client.get(f"/api/v1/sync/documents/{DOC_KEY}").status_code == 404


@pytest.mark.django_db
def test_admin_can_browse_cloud_documents(auth_client, client):
    sync_client, _user = auth_client
    push(sync_client, documents=[document_payload()], summaries=[summary_payload()])

    staff = User.objects.create_superuser(phone="13900000009", password=PASSWORD)
    client.force_login(staff)
    page = client.get("/admin/sync/clouddocument/")
    assert page.status_code == 200
    assert "示例视频" in page.content.decode()
    summary_page = client.get("/admin/sync/cloudsummary/")
    assert summary_page.status_code == 200
