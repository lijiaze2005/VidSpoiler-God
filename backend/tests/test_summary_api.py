import json

import pytest
from fastapi.testclient import TestClient

from app.config import settings as app_settings
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import Document, SummaryDocument
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _database():
    """TestClient 不经 context manager 起不到 lifespan，这里显式建表。"""

    init_database()


def _seed_summary() -> str:
    init_database()
    with SessionLocal() as session:
        document = Document(
            title="示例视频",
            platform="bilibili",
            source_type="url",
            source_value="https://example.com/v/1",
            status="draft",
        )
        session.add(document)
        session.flush()
        summary = SummaryDocument(
            document_id=document.id,
            title="示例视频 · 会议与访谈纪要",
            doc_type="meeting",
            options=json.dumps({"sections": ["summary", "points"]}, ensure_ascii=False),
            status="ready",
            content_html="<h2>一句话摘要</h2><p>内容</p>",
            content_markdown="## 一句话摘要\n内容",
        )
        session.add(summary)
        session.commit()
        return summary.id


def test_summary_options_endpoint_lists_groups():
    payload = client.get("/api/summary-options").json()
    ids = [group["id"] for group in payload["groups"]]
    assert ids[:2] == ["sections", "elements"]
    # 文档类型不再是用户选项，但归档用的显示名还在
    assert "doc_type" not in ids
    assert payload["labels"]["doc_type"]["meeting"] == "会议与访谈纪要"


def test_summary_status_reports_env_file():
    payload = client.get("/api/summary-status").json()
    assert payload["ready"] is True
    assert payload["env_file"].endswith(".env.local")


def test_job_creation_rejects_bad_options():
    response = client.post(
        "/api/jobs",
        json={
            "source_type": "url",
            "source": "https://www.bilibili.com/video/BV1xx411c7mD",
            "summary_options": {"detail": "not-a-detail"},
        },
    )
    assert response.status_code == 422
    assert "detail" in response.text


def test_job_creation_stores_option_snapshot():
    response = client.post(
        "/api/jobs",
        json={
            "source_type": "url",
            "source": "https://www.bilibili.com/video/BV1xx411c7mD",
            "summary_options": {"sections": ["summary", "glossary"], "detail": "deep"},
        },
    )
    assert response.status_code == 201
    assert response.json()["stage"] == "waiting"
    with SessionLocal() as session:
        job_id = response.json()["id"]
        from app.infrastructure.models import Job

        snapshot = json.loads(session.get(Job, job_id).summary_options)
    assert snapshot["detail"] == "deep"
    # 文档类型由模型判断，快照里不再有它
    assert "doc_type" not in snapshot
    # 用户勾的章节照旧存快照
    assert "glossary" in snapshot["sections"]


def test_submit_is_blocked_without_key(monkeypatch):
    monkeypatch.setattr(app_settings, "deepseek_api_key", "")
    response = client.post(
        "/api/jobs",
        json={"source_type": "url", "source": "https://www.bilibili.com/video/BV1xx411c7mD"},
    )
    assert response.status_code == 400
    assert "设置" in response.text


def test_preflight_returns_estimate_and_tokens():
    payload = client.post(
        "/api/job-batches/preflight",
        json={"sources": ["https://www.bilibili.com/video/BV1xx411c7mD"]},
    ).json()
    assert payload["estimate"]["total_seconds"] > 0
    assert payload["estimate"]["total_high_seconds"] >= payload["estimate"]["total_seconds"]
    assert payload["estimated_tokens"] > 0
    assert payload["summary_ready"] is True


def test_summaries_list_and_detail():
    summary_id = _seed_summary()
    listing = client.get("/api/summaries").json()
    assert any(item["id"] == summary_id for item in listing["items"])
    detail = client.get(f"/api/summaries/{summary_id}").json()
    assert detail["content_html"].startswith("<h2>")
    # 类型存在总结自己身上（模型判断出来的归档口径），选项快照里没有它
    assert detail["doc_type"] == "meeting"
    assert "doc_type" not in detail["options"]
    assert detail["document_title"] == "示例视频"
    assert detail["platform"] == "bilibili"


def test_summary_content_and_title_update():
    summary_id = _seed_summary()
    updated = client.put(
        f"/api/summaries/{summary_id}/content",
        json={"html": "<h2>改写</h2><p>新内容</p>"},
    )
    assert updated.status_code == 200
    assert updated.json()["content_html"] == "<h2>改写</h2><p>新内容</p>"
    # Markdown 同步重算，搜索与导出都照它走
    assert "改写" in updated.json()["content_markdown"]
    renamed = client.put(f"/api/summaries/{summary_id}", json={"title": "新标题"})
    assert renamed.json()["title"] == "新标题"
    # 名字两边的空白不写进库；只有空白的名字直接拒绝，别把标题改成一片空
    trimmed = client.put(f"/api/summaries/{summary_id}", json={"title": "  带空格的名字  "})
    assert trimmed.json()["title"] == "带空格的名字"
    assert client.put(f"/api/summaries/{summary_id}", json={"title": "   "}).status_code == 422


def test_summary_search_and_filter():
    _seed_summary()
    assert client.get("/api/summaries", params={"q": "示例"}).json()["items"]
    assert client.get("/api/summaries", params={"doc_type": "meeting"}).json()["items"]
    assert client.get("/api/summaries", params={"doc_type": "course"}).json()["items"] == []


def test_summary_delete_returns_204():
    summary_id = _seed_summary()
    removed = client.delete(f"/api/summaries/{summary_id}")
    assert removed.status_code == 200
    assert removed.json() == {"id": summary_id, "removed": True}
    assert client.get(f"/api/summaries/{summary_id}").status_code == 404


def test_retry_summary_on_missing_job_returns_404():
    assert client.post("/api/jobs/not-a-job/retry-summary").status_code == 404


def test_regenerate_creates_queued_summary_job():
    summary_id = _seed_summary()
    response = client.post(
        f"/api/summaries/{summary_id}/regenerate",
        json={"summary_options": {"sections": ["summary", "points"], "detail": "deep"}},
    )
    assert response.status_code == 201
    payload = response.json()
    assert payload["status"] == "queued"
    assert payload["stage"] == "summarizing"
    assert payload["document_id"]


def test_summary_export_docx_returns_word_file():
    summary_id = _seed_summary()
    response = client.get(f"/api/summaries/{summary_id}/export", params={"format": "docx"})
    assert response.status_code == 200
    assert response.content.startswith(b"PK")
    assert "wordprocessingml" in response.headers["content-type"]
    assert "attachment" in response.headers["content-disposition"]


def test_summary_export_rejects_unknown_format():
    summary_id = _seed_summary()
    response = client.get(f"/api/summaries/{summary_id}/export", params={"format": "rtf"})
    assert response.status_code == 400


def test_document_export_supports_docx():
    init_database()
    with SessionLocal() as session:
        document = Document(
            title="文案导出示例",
            platform="local",
            source_type="file",
            source_value="example.mp4",
            status="draft",
        )
        session.add(document)
        session.flush()
        from app.infrastructure.models import TranscriptSegment

        document.segments.append(
            TranscriptSegment(position=0, start_ms=0, text="第一段内容", raw_text="第一段内容")
        )
        session.commit()
        document_id = document.id
    response = client.get(f"/api/documents/{document_id}/export", params={"format": "docx"})
    assert response.status_code == 200
    assert response.content.startswith(b"PK")
