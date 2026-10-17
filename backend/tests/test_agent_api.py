import json

from fastapi.testclient import TestClient

from app.api import router as router_module
from app.application.knowledge_agent import (
    Chunk,
    KnowledgeBase,
    KnowledgeResult,
    Source,
)
from app.application.memory import propose_memory
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import Document, SummaryDocument
from app.main import app


def test_job_accepts_smart_summary_mode() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/jobs",
            json={
                "source_type": "url",
                "source": "https://www.bilibili.com/video/BV1agentsmart",
                "summary_agent_mode": "smart",
            },
        )

    assert response.status_code == 201
    assert response.json()["summary_agent_mode"] == "smart"


def test_summary_detail_exposes_agent_trace_and_quality() -> None:
    init_database()
    with SessionLocal() as session:
        document = Document(
            title="Agent 课程",
            platform="local",
            source_type="file",
            source_value="agent.mp4",
            status="draft",
        )
        session.add(document)
        session.flush()
        summary = SummaryDocument(
            document_id=document.id,
            title="Agent 课程总结",
            doc_type="course",
            status="ready",
            content_html="<p>正文</p>",
            content_markdown="正文",
            options="{}",
            agent_mode="smart",
            agent_trace=json.dumps(
                [{"action": "inspect_video", "label": "查看视频"}],
                ensure_ascii=False,
            ),
            quality_report=json.dumps(
                {"evidence_count": 2, "fallback_used": False},
                ensure_ascii=False,
            ),
            evidence_count=2,
        )
        session.add(summary)
        session.commit()
        summary_id = summary.id

    with TestClient(app) as client:
        response = client.get(f"/api/summaries/{summary_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["agent_mode"] == "smart"
    assert body["evidence_count"] == 2
    assert body["agent_trace"][0]["action"] == "inspect_video"
    assert body["quality_report"]["fallback_used"] is False


def test_memory_api_can_confirm_and_delete_candidate() -> None:
    init_database()
    with SessionLocal() as session:
        item = propose_memory(
            session,
            content="回答时先给结论",
            kind="preference",
            scope="global",
        )
        assert item is not None
        memory_id = item.id

    with TestClient(app) as client:
        listed = client.get("/api/memories?status=candidate")
        assert listed.status_code == 200
        assert any(row["id"] == memory_id for row in listed.json())

        confirmed = client.post(f"/api/memories/{memory_id}/confirm")
        assert confirmed.status_code == 200
        assert confirmed.json()["status"] == "active"

        removed = client.delete(f"/api/memories/{memory_id}")
        assert removed.status_code == 200
        assert removed.json()["removed"] is True


def test_knowledge_deep_mode_returns_evidence_and_memory(monkeypatch) -> None:
    source = Source(id="S1", kind="video", title="课程", ref="doc-1")
    base = KnowledgeBase(
        sources=[source],
        chunks=[
            Chunk(
                source=source,
                text="画面里写着 pip install example。",
                key="S1#V1",
                kind="frame_ocr",
            )
        ],
        memory_context=["- [preference] 先给结论"],
    )
    result = KnowledgeResult(
        answer="先安装依赖 [S1]。",
        answer_html="<p>先安装依赖 [S1]。</p>",
        sources=[source],
        citations=[],
        conflicts=[],
        review_note="核对通过",
        steps=[],
        agent_mode="deep",
        evidence=[
            {
                "id": "S1#V1",
                "source_id": "S1",
                "source_ref": "doc-1",
                "title": "课程",
                "platform": "local",
                "kind": "frame_ocr",
                "text": "画面里写着 pip install example。",
                "timecode": "00:04",
                "confidence": 0.9,
            }
        ],
        memory_used=["- [preference] 先给结论"],
        fallback_notes=[],
    )
    monkeypatch.setattr(
        router_module, "build_knowledge_base", lambda *_args, **_kwargs: (base, [])
    )
    monkeypatch.setattr(
        router_module, "build_knowledge_provider", lambda *_args, **_kwargs: object()
    )
    monkeypatch.setattr(
        router_module, "ask_knowledge", lambda *_args, **_kwargs: result
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/knowledge/ask",
            json={
                "question": "怎么安装依赖？",
                "summary_ids": ["summary-1"],
                "agent_mode": "deep",
            },
        )

    assert response.status_code == 200
    body = response.json()
    assert body["agent_mode"] == "deep"
    assert body["evidence"][0]["kind"] == "frame_ocr"
    assert body["memory_used"] == ["- [preference] 先给结论"]
