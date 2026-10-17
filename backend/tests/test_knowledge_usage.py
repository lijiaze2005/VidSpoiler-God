import json

from app.application.knowledge_agent import (
    Chunk,
    KnowledgeBase,
    Source,
    ask,
    estimate_knowledge_tokens,
)
from app.application.token_usage import TokenUsageTracker, TrackingProvider
from app.infrastructure.deepseek import Completion


class TwoStepProvider:
    def __init__(self) -> None:
        self.actions = [
            {"action": "search", "query": "普朗克", "reason": "先找证据"},
            {"action": "answer", "answer": "普朗克提出能量子 [S1]。", "reason": "证据足够"},
        ]

    def complete(self, system, user, *, max_tokens, temperature=0.3):
        if "自主研究" in system:
            text = json.dumps(self.actions.pop(0), ensure_ascii=False)
        elif "核对员" in system:
            text = '{"verdict":"pass","issues":[],"conflicts":[]}'
        else:
            text = "普朗克提出能量子 [S1]。"
        return Completion(text=text, prompt_tokens=12, completion_tokens=4)


def _base() -> KnowledgeBase:
    source = Source(id="S1", kind="summary", title="笔记", ref="s1")
    return KnowledgeBase(
        sources=[source],
        chunks=[
            Chunk(source=source, text="普朗克提出能量子假说。" * 40, key="S1#1"),
            Chunk(source=source, text="能量只能一份一份地吸收或发射。" * 40, key="S1#2"),
        ],
    )


def test_knowledge_estimate_returns_a_monotonic_range():
    estimate = estimate_knowledge_tokens("普朗克提出了什么？", _base(), agent_mode="deep")

    assert 0 < estimate.prompt_tokens
    assert 0 < estimate.completion_tokens
    assert estimate.low_tokens <= estimate.high_tokens
    assert estimate.low_tokens <= estimate.total_tokens <= estimate.high_tokens


def test_knowledge_estimate_grows_with_more_material_and_deep_mode():
    short = KnowledgeBase(
        sources=_base().sources,
        chunks=[_base().chunks[0]],
    )
    deep = estimate_knowledge_tokens("问题", _base(), agent_mode="deep")
    quick_short = estimate_knowledge_tokens("问题", short, agent_mode="quick")

    assert deep.high_tokens > quick_short.high_tokens


def test_ask_reports_steps_while_it_runs():
    seen = []
    result = ask(
        TwoStepProvider(),
        "普朗克提出了什么？",
        _base(),
        on_step=seen.append,
    )

    assert [step.label for step in seen][:2] == ["检索", "作答"]
    assert len(seen) == len(result.steps)


def test_tracked_provider_matches_the_final_knowledge_usage():
    tracker = TokenUsageTracker()

    result = ask(
        TrackingProvider(TwoStepProvider(), tracker),
        "普朗克提出了什么？",
        _base(),
    )

    assert tracker.total_tokens == result.prompt_tokens + result.completion_tokens
