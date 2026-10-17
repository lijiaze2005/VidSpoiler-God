from pathlib import Path

from app.application import visual_evidence
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import Document, VideoEvidence


def test_collect_visual_evidence_stores_ocr_rows(monkeypatch, tmp_path: Path) -> None:
    init_database()
    frame = tmp_path / "frame.jpg"
    frame.write_bytes(b"fake")
    monkeypatch.setattr(
        visual_evidence,
        "_extract_frames",
        lambda _source, _workspace, **_kwargs: [(frame, 1200)],
    )
    monkeypatch.setattr(
        visual_evidence,
        "_ocr_image",
        lambda _frame: ("幻灯片：pip install example", 0.88),
    )

    with SessionLocal() as session:
        document = Document(
            title="课程",
            platform="local",
            source_type="file",
            source_value="course.mp4",
            status="draft",
        )
        session.add(document)
        session.commit()
        result = visual_evidence.collect_visual_evidence(
            session,
            document,
            tmp_path / "course.mp4",
            tmp_path,
        )
        rows = session.query(VideoEvidence).filter_by(document_id=document.id).all()

    assert result.evidence_count == 1
    assert result.ocr_available is True
    assert rows[0].text.startswith("幻灯片")
    assert rows[0].start_ms == 1200


def test_collect_visual_evidence_degrades_without_ocr(monkeypatch, tmp_path: Path) -> None:
    init_database()
    frame = tmp_path / "frame.jpg"
    frame.write_bytes(b"fake")
    monkeypatch.setattr(
        visual_evidence,
        "_extract_frames",
        lambda _source, _workspace, **_kwargs: [(frame, 1200)],
    )
    monkeypatch.setattr(visual_evidence, "_ocr_image", lambda _frame: None)

    with SessionLocal() as session:
        document = Document(
            title="课程",
            platform="local",
            source_type="file",
            source_value="course.mp4",
            status="draft",
        )
        session.add(document)
        session.commit()
        result = visual_evidence.collect_visual_evidence(
            session,
            document,
            tmp_path / "course.mp4",
            tmp_path,
        )
        rows = session.query(VideoEvidence).filter_by(document_id=document.id).all()

    assert result.evidence_count == 0
    assert result.ocr_available is False
    assert "OCR" in result.note
    assert rows == []
