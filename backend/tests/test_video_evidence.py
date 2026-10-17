from app.application.video_evidence import (
    EvidenceItem,
    build_document_evidence,
    format_evidence,
    search_evidence,
)
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import Document, TranscriptSegment, VideoEvidence


def _seed_document(session) -> Document:
    document = Document(
        title="课程视频",
        platform="local",
        source_type="file",
        source_value="course.mp4",
        status="draft",
    )
    document.segments.extend(
        [
            TranscriptSegment(
                position=1,
                start_ms=1000,
                end_ms=5000,
                text="第一步先安装依赖，然后初始化项目。",
            ),
            TranscriptSegment(
                position=2,
                start_ms=6000,
                end_ms=9000,
                text="第二步配置模型和密钥。",
            ),
        ]
    )
    session.add(document)
    session.flush()
    session.add(
        VideoEvidence(
            document_id=document.id,
            kind="frame_ocr",
            text="终端命令：pip install example",
            start_ms=1200,
            end_ms=1200,
            confidence=0.86,
        )
    )
    session.commit()
    return document


def test_document_evidence_includes_transcript_and_visual_text() -> None:
    init_database()
    with SessionLocal() as session:
        document = _seed_document(session)
        items = build_document_evidence(session, document)

    assert {item.kind for item in items} == {"transcript", "frame_ocr"}
    assert any("pip install" in item.text for item in items)
    assert all(item.document_id == document.id for item in items)


def test_evidence_search_can_target_visual_text() -> None:
    items = [
        EvidenceItem(
            id="t1",
            document_id="d1",
            kind="transcript",
            title="课程",
            text="先安装依赖，然后初始化项目。",
        ),
        EvidenceItem(
            id="v1",
            document_id="d1",
            kind="frame_ocr",
            title="课程",
            text="终端命令：pip install example",
            start_ms=1200,
        ),
    ]

    hits = search_evidence(items, "pip install", kinds={"frame_ocr"})

    assert hits[0].id == "v1"
    assert "pip install" in format_evidence(hits)


def test_evidence_search_prefers_exact_terms() -> None:
    items = [
        EvidenceItem(
            id="a",
            document_id="d1",
            kind="transcript",
            title="无关",
            text="今天讲红烧肉怎么做。",
        ),
        EvidenceItem(
            id="b",
            document_id="d1",
            kind="transcript",
            title="相关",
            text="普朗克提出能量子假说。",
        ),
    ]

    hits = search_evidence(items, "能量子")

    assert hits[0].id == "b"
