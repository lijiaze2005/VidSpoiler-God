"""模型用量的统一累计器。

总结和知识询问都会在一条链路里调用多次模型（分段、成文、审稿、Agent 决策）。
每个模型客户端只知道自己那一次调用用了多少 token，所以这里用一个跨调用累计的
tracker，把每次返回的 usage 加起来；调用方只负责在回调里把累计值写进任务。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from app.infrastructure.deepseek import Completion


@dataclass(slots=True)
class TokenUsageTracker:
    on_change: Callable[[TokenUsageTracker], None] | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    calls: int = 0

    def record(self, completion: Completion) -> None:
        self.prompt_tokens += max(0, int(completion.prompt_tokens))
        self.completion_tokens += max(0, int(completion.completion_tokens))
        self.calls += 1
        if self.on_change is not None:
            self.on_change(self)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class TrackingProvider:
    """Provider 的透明包装：只累计用量，不改提示词、结果与重试行为。"""

    def __init__(self, provider, tracker: TokenUsageTracker) -> None:
        self._provider = provider
        self._tracker = tracker

    def complete(
        self, system: str, user: str, *, max_tokens: int, temperature: float = 0.3
    ) -> Completion:
        completion = self._provider.complete(
            system,
            user,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        self._tracker.record(completion)
        return completion

    def complete_once(
        self, system: str, user: str, *, max_tokens: int, temperature: float = 0.3
    ) -> Completion:
        completion = self._provider.complete_once(
            system,
            user,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        self._tracker.record(completion)
        return completion
