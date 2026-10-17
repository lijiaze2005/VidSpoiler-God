import pytest

from app.application.summarization import SummaryRequest, generate_summary, save_summary
from app.domain.summary_options import parse_summary_options
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.deepseek import Completion, DeepSeekError
from app.infrastructure.models import Document, Job


class ScriptedProvider:
    """按调用顺序返回预设结果，同时记录收到的提示词。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls: list[tuple[str, str]] = []

    def complete(self, system, user, *, max_tokens, temperature=0.3):
        self.calls.append((system, user))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Completion(text=reply, prompt_tokens=100, completion_tokens=50)


class AutoProvider:
    """按提示词类型自动作答：分段提要回要点，成文/补章节回完整章节。"""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []

    def complete(self, system, user, *, max_tokens, temperature=0.3):
        self.calls.append((system, user))
        if "请提炼这一段的要点" in user:
            return Completion(text="[00:01] 要点", prompt_tokens=100, completion_tokens=50)
        titles = [line.strip() for line in user.splitlines() if line.strip().startswith("## ")]
        body = "\n".join(f"{title}\n{_BODY}" for title in titles)
        return Completion(text=body, prompt_tokens=100, completion_tokens=50)


# 字数要够，才会走「分段提要 → 汇总」这条长文路线（估算 token 超过 24000）
LONG_TRANSCRIPT = "\n".join("内容" * 600 for _ in range(60))


SUMMARY_OPTIONS = parse_summary_options(
    {"sections": ["summary", "points", "actions"]}
)
# 真实生成结果都有几百字，这里按同样的量级造夹具，才能穿过「太短」校验
_BODY = "这是用于校验的正文内容，需要足够长才代表真实生成结果。" * 8
# 模型要在第一行回一个归档用的类型标记（成稿里会被去掉）
TYPE_MARKER = "类型：meeting\n"
COMPLETE_MARKDOWN = (
    f"{TYPE_MARKER}## 一句话摘要\n{_BODY}\n## 核心观点\n- 观点\n## 行动项与待办\n- 待办"
)
REPAIR_MARKDOWN = f"## 核心观点\n- 观点\n{_BODY}\n## 行动项与待办\n- 待办"


def _request(transcript: str, options=SUMMARY_OPTIONS):
    return SummaryRequest(
        options=options, transcript=transcript, title="测试视频", document_id="doc-1"
    )


def test_short_transcript_uses_single_call():
    provider = ScriptedProvider([COMPLETE_MARKDOWN])
    result = generate_summary(provider, _request("转写稿"), clock=lambda: 0.0)
    assert result.chunk_count == 1
    assert len(provider.calls) == 1
    assert result.html.startswith("<h2>")
    assert result.prompt_tokens == 100


def test_long_transcript_uses_digest_then_merge():
    provider = AutoProvider()
    result = generate_summary(provider, _request(LONG_TRANSCRIPT), clock=lambda: 0.0)
    assert result.chunk_count >= 2
    assert len(provider.calls) == result.chunk_count + 1
    assert "分段要点" in provider.calls[-1][1]


def test_missing_sections_trigger_one_repair_call():
    provider = ScriptedProvider([f"## 一句话摘要\n{_BODY}", REPAIR_MARKDOWN])
    result = generate_summary(provider, _request("转写稿"), clock=lambda: 0.0)
    assert len(provider.calls) == 2
    assert "## 核心观点" in result.markdown
    assert "## 行动项与待办" in result.markdown


def test_provider_errors_propagate_with_code():
    provider = ScriptedProvider([DeepSeekError(DeepSeekError.QUOTA, "余额不足")])
    with pytest.raises(DeepSeekError) as excinfo:
        generate_summary(provider, _request("转写稿"), clock=lambda: 0.0)
    assert excinfo.value.code == DeepSeekError.QUOTA


def test_too_short_result_raises_empty():
    provider = ScriptedProvider(["短"])
    with pytest.raises(DeepSeekError) as excinfo:
        generate_summary(provider, _request("转写稿"), clock=lambda: 0.0)
    assert excinfo.value.code == DeepSeekError.EMPTY


def test_progress_callback_reports_last_chunk():
    provider = AutoProvider()
    seen: list[tuple[int, int, str]] = []
    generate_summary(
        provider,
        _request(LONG_TRANSCRIPT),
        on_progress=lambda index, total, message: seen.append((index, total, message)),
        clock=lambda: 0.0,
    )
    assert seen and seen[-1][0] == seen[-1][1]
    assert any("汇总" in message for _, _, message in seen)


def test_save_summary_writes_row_and_links_job():
    init_database()
    provider = ScriptedProvider([COMPLETE_MARKDOWN])
    result = generate_summary(provider, _request("转写稿"), clock=lambda: 0.0)
    with SessionLocal() as session:
        document = Document(
            title="测试视频",
            platform="bilibili",
            source_type="url",
            source_value="https://example.com/v/3",
            status="draft",
        )
        job = Job(platform="bilibili", source_type="url", source_value="x")
        session.add_all([document, job])
        session.commit()
        summary = save_summary(
            session,
            document=document,
            job=job,
            options=SUMMARY_OPTIONS,
            result=result,
            model="deepseek-chat",
        )
        assert summary.document_id == document.id
        # 类型是模型自己判断的（从成稿第一行的标记取）
        assert summary.doc_type == "meeting"
        assert summary.title.endswith("· 会议与访谈纪要")
        # 标记行只是归档用，不该留在成稿里
        assert "类型：" not in summary.content_markdown
        assert "类型：" not in summary.content_html
        assert summary.status == "ready"
        assert summary.model == "deepseek-chat"
        assert job.summary_document_id == summary.id
