from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.application import sync_service
from app.application.services import delete_document
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import Document, SummaryDocument, SyncDeletion, TranscriptSegment
from app.infrastructure.sync_client import SyncError
from app.main import app

client = TestClient(app)


@pytest.fixture
def logged_in(monkeypatch):
    from app.api import sync as sync_api_module

    monkeypatch.setattr(sync_service, "read_token", lambda: "test-token")
    monkeypatch.setattr(sync_api_module, "read_token", lambda: "test-token")


@pytest.fixture
def remote(monkeypatch):
    """假服务端：记录收到的请求体，返回可配置的结果。"""

    calls: list[dict] = []

    def fake_push(payload, *, token):
        calls.append({"payload": payload, "token": token})
        return {"accepted": {"documents": 1, "summaries": 1, "deletions": 0}, "skipped": []}

    monkeypatch.setattr(sync_service.sync_client, "push", fake_push)
    return calls


def _seed(session) -> tuple[str, str]:
    document = Document(
        title="示例视频",
        platform="bilibili",
        source_type="url",
        source_value="https://example.com/v/1",
        status="draft",
        word_count=12,
    )
    session.add(document)
    session.flush()
    document.segments.append(
        TranscriptSegment(position=0, start_ms=0, text="第一句", raw_text="第一句")
    )
    summary = SummaryDocument(
        document_id=document.id,
        title="示例视频 · 通用视频摘要",
        doc_type="general",
        options=json.dumps({"doc_type": "general"}, ensure_ascii=False),
        status="ready",
        content_html="<h2>一句话摘要</h2><p>内容</p>",
        content_markdown="## 一句话摘要\n内容",
        prompt_tokens=100,
        completion_tokens=20,
    )
    session.add(summary)
    session.commit()
    return document.id, summary.id


def _mark_everything_synced() -> None:
    """把库里已有的数据标成「已同步」。

    用例共用一个库，别的用例留下的待同步数据会挤占本轮的批次（每批上限 10 条），
    所以开测前先清场，只留下本用例新建的那几条。
    """

    with SessionLocal() as session:
        now = datetime.now(UTC)
        # 与同步服务同样的写法：显式写回 updated_at，避免 onupdate 把它顶到当前时间
        session.query(Document).update(
            {Document.synced_at: now, Document.updated_at: Document.updated_at}
        )
        session.query(SummaryDocument).update(
            {SummaryDocument.synced_at: now, SummaryDocument.updated_at: SummaryDocument.updated_at}
        )
        session.query(SyncDeletion).delete()
        session.commit()


def test_push_uploads_and_marks_synced(logged_in, remote):
    init_database()
    _mark_everything_synced()
    with SessionLocal() as session:
        document_id, summary_id = _seed(session)
        assert sync_service.pending_counts(session)["documents"] >= 1

        result = sync_service.push_once(session)
        assert result["pushed"] >= 2
        # 不断言全局计数（同一个库里的其它测试也会留下数据），只看这条自己的状态
        document = session.get(Document, document_id)
        summary = session.get(SummaryDocument, summary_id)
        assert document.synced_at is not None
        assert summary.synced_at is not None

    payload = remote[0]["payload"]
    assert remote[0]["token"] == "test-token"
    ours = next(item for item in payload["documents"] if item["remote_key"] == document_id)
    assert ours["title"] == "示例视频"
    assert ours["body_text"] == "第一句"
    ours_summary = next(
        item for item in payload["summaries"] if item["remote_key"] == summary_id
    )
    assert ours_summary["doc_type"] == "general"
    assert ours_summary["options"] == {"doc_type": "general"}
    assert ours_summary["prompt_tokens"] == 100


def test_push_requires_login(monkeypatch):
    init_database()
    monkeypatch.setattr(sync_service, "read_token", lambda: None)
    with SessionLocal() as session, pytest.raises(SyncError) as excinfo:
        sync_service.push_once(session)
    assert excinfo.value.code == "UNAUTHORIZED"


def test_skipped_items_do_not_retry_forever(logged_in, monkeypatch):
    init_database()
    _mark_everything_synced()
    monkeypatch.setattr(
        sync_service.sync_client,
        "push",
        lambda payload, *, token: {
            "accepted": {"documents": 0, "summaries": 0, "deletions": 0},
            "skipped": [{"kind": "document", "remote_key": "x", "reason": "云端版本更新"}],
        },
    )
    with SessionLocal() as session:
        document_id, summary_id = _seed(session)
        result = sync_service.push_once(session)
        assert result["skipped"] >= 1
        # 被跳过的也标成已同步，否则每轮都会重推
        assert session.get(Document, document_id).synced_at is not None
        assert session.get(SummaryDocument, summary_id).synced_at is not None


def test_failure_records_last_error(logged_in, monkeypatch):
    init_database()

    def fail(payload, *, token):
        raise SyncError("SERVER_UNREACHABLE", "连不上账号服务端")

    monkeypatch.setattr(sync_service.sync_client, "push", fail)
    with SessionLocal() as session:
        _seed(session)
        with pytest.raises(SyncError):
            sync_service.push_once(session)
        state = sync_service.read_state(session)
        assert "连不上" in state["last_error"]


def test_deleting_document_records_tombstones(logged_in):
    init_database()
    with SessionLocal() as session:
        document_id, summary_id = _seed(session)
        document = session.get(Document, document_id)
        delete_document(session, document)
        rows = {
            (item.kind, item.remote_key)
            for item in session.query(SyncDeletion).all()
        }
    assert ("document", document_id) in rows
    assert ("summary", summary_id) in rows


def test_deleting_summary_through_api_records_tombstone(logged_in):
    init_database()
    with SessionLocal() as session:
        _document_id, summary_id = _seed(session)
    response = client.delete(f"/api/summaries/{summary_id}")
    assert response.status_code == 200
    with SessionLocal() as session:
        kinds = [item.kind for item in session.query(SyncDeletion).all()]
    assert "summary" in kinds


def test_status_and_run_endpoints(logged_in, remote, monkeypatch):
    init_database()
    _mark_everything_synced()
    with SessionLocal() as session:
        _seed(session)
    monkeypatch.setattr(sync_service.sync_client, "server_reachable", lambda: True)

    status = client.get("/api/sync/status").json()
    assert status["logged_in"] is True
    assert status["pending"]["documents"] >= 1
    assert status["server_reachable"] is True

    run = client.post("/api/sync/run").json()
    # 同一个库里可能有别的用例留下的待同步数据，所以只要求「至少把这一批推上去了」
    assert run["result"]["pushed"] >= 2
    assert run["status"]["last_push_at"]


def test_run_endpoint_requires_login(monkeypatch):
    init_database()
    monkeypatch.setattr(sync_service, "read_token", lambda: None)
    response = client.post("/api/sync/run")
    assert response.status_code == 401
    assert "登录" in response.json()["detail"]
