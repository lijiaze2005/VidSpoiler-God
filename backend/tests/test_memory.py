from app.application.memory import (
    confirm_memory,
    delete_memory,
    list_memories,
    memory_context,
    propose_memory,
    search_memories,
)
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.models import Document, MemoryItem


def _clear_memories() -> None:
    with SessionLocal() as session:
        session.query(MemoryItem).delete()
        session.commit()


def test_memory_candidate_becomes_searchable_after_confirmation() -> None:
    init_database()
    _clear_memories()
    with SessionLocal() as session:
        document = Document(
            title="转岗课程",
            platform="local",
            source_type="file",
            source_value="course.mp4",
            status="draft",
        )
        session.add(document)
        session.commit()

        item = propose_memory(
            session,
            content="受众是准备转岗的新人",
            kind="preference",
            scope="document",
            scope_ref=document.id,
            source_document_id=document.id,
        )
        assert item is not None
        assert item.status == "candidate"
        assert search_memories(session, "转岗") == []

        confirmed = confirm_memory(session, item.id)
        assert confirmed is not None and confirmed.status == "active"
        hits = search_memories(session, "转岗", document_id=document.id)
        assert [hit.content for hit in hits] == ["受众是准备转岗的新人"]
        assert "受众是准备转岗的新人" in memory_context(
            session, document_id=document.id
        )


def test_memory_proposals_are_deduplicated() -> None:
    init_database()
    _clear_memories()
    with SessionLocal() as session:
        first = propose_memory(
            session,
            content="偏好逐段详尽",
            kind="preference",
            scope="global",
        )
        second = propose_memory(
            session,
            content="偏好逐段详尽",
            kind="preference",
            scope="global",
        )

        assert first is not None
        assert second is not None
        assert first.id == second.id
        assert len(list_memories(session)) == 1


def test_memory_can_be_deleted() -> None:
    init_database()
    _clear_memories()
    with SessionLocal() as session:
        item = propose_memory(
            session,
            content="风险：数字缺少来源",
            kind="risk",
            scope="global",
        )
        assert item is not None
        assert delete_memory(session, item.id) is True
        assert list_memories(session) == []
