"""合并后的「总结文档」栏目在接口层的行为。

栏目里一行 = 一个视频：总结稿一个入口、文案一个入口，两个并列。
没有出稿的文案不进这个栏目，所以列表要能按「有 ready 总结稿」过滤，
而且每条文案都要带上它最新那份成稿的 id——行里那两个入口都要能直接点。
"""

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import Document, SummaryDocument
from app.main import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def _database():
    """测试库整个会话共用：每个用例先清干净，免得看到上一条用例造的数据。"""

    init_database()
    with SessionLocal() as session:
        session.execute(delete(SummaryDocument))
        session.execute(delete(Document))
        session.commit()


def _seed_document(title: str, *, uploader: str | None = None) -> str:
    with SessionLocal() as session:
        document = Document(
            title=title,
            platform="bilibili",
            source_type="url",
            source_value=f"https://example.com/{title}",
            status="draft",
            uploader=uploader,
        )
        session.add(document)
        session.commit()
        return document.id


def _seed_summary(
    document_id: str,
    title: str,
    *,
    status: str = "ready",
    minutes_ago: int = 0,
) -> str:
    with SessionLocal() as session:
        summary = SummaryDocument(
            document_id=document_id,
            title=title,
            doc_type="general",
            options=json.dumps({"doc_type": "general"}, ensure_ascii=False),
            status=status,
            content_html="<h2>一句话摘要</h2><p>内容</p>",
            content_markdown="## 一句话摘要\n内容",
            created_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
        )
        session.add(summary)
        session.commit()
        return summary.id


def _listed_ids(**params) -> list[str]:
    return [item["id"] for item in client.get("/api/documents", params=params).json()["items"]]


def test_list_skips_documents_without_a_ready_summary():
    kept = _seed_document("有稿子的视频")
    _seed_summary(kept, "有稿子的视频 · 通用")
    _seed_document("只提取了文案的视频")
    failed = _seed_document("总结失败了的视频")
    _seed_summary(failed, "失败稿", status="failed")

    assert _listed_ids(only_with_summary=1) == [kept]


def test_list_without_the_flag_still_returns_everything():
    first = _seed_document("甲")
    second = _seed_document("乙")
    assert sorted(_listed_ids()) == sorted([first, second])


def test_row_carries_the_latest_ready_summary():
    document_id = _seed_document("两稿的视频")
    _seed_summary(document_id, "旧稿", minutes_ago=60)
    newest = _seed_summary(document_id, "新稿")

    row = client.get("/api/documents", params={"only_with_summary": 1}).json()["items"][0]
    assert row["summary"]["id"] == newest
    assert row["summary"]["title"] == "新稿"
    assert row["summary"]["count"] == 2


def test_failed_summary_is_not_offered_as_the_entry():
    document_id = _seed_document("新稿失败了的视频")
    ready = _seed_summary(document_id, "还能用的旧稿", minutes_ago=30)
    _seed_summary(document_id, "失败的新稿", status="failed")

    row = client.get("/api/documents", params={"only_with_summary": 1}).json()["items"][0]
    assert row["summary"]["id"] == ready
    assert row["summary"]["count"] == 1


def test_detail_carries_the_entry_too():
    """文案编辑页要靠它给出「查看总结稿」的入口。"""

    document_id = _seed_document("详情页的视频")
    summary_id = _seed_summary(document_id, "详情页的稿子")

    payload = client.get(f"/api/documents/{document_id}").json()
    assert payload["summary"]["id"] == summary_id


def test_versions_endpoint_lists_ready_summaries_newest_first():
    document_id = _seed_document("多版本视频")
    older = _seed_summary(document_id, "旧稿", minutes_ago=60)
    newest = _seed_summary(document_id, "新稿")
    _seed_summary(document_id, "失败稿", status="failed")

    items = client.get(f"/api/documents/{document_id}/summaries").json()
    assert [item["id"] for item in items] == [newest, older]


def test_versions_endpoint_is_empty_for_a_document_without_summaries():
    document_id = _seed_document("没有稿子的视频")
    assert client.get(f"/api/documents/{document_id}/summaries").json() == []


def test_bundle_export_follows_the_same_filter():
    """列表里看不见的文案不该出现在压缩包里——筛出来的和导出来的必须是一回事。"""

    kept = _seed_document("有稿子的视频")
    _seed_summary(kept, "有稿子的视频 · 通用")
    _seed_document("只提取了文案的视频")

    response = client.get(
        "/api/documents/export", params={"only_with_summary": 1, "format": "txt"}
    )
    assert response.status_code == 200
    with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
        assert len(bundle.namelist()) == 1

    everything = client.get("/api/documents/export", params={"format": "txt"})
    with zipfile.ZipFile(io.BytesIO(everything.content)) as bundle:
        assert len(bundle.namelist()) == 2
