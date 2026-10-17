from app.application.token_usage import TokenUsageTracker, TrackingProvider
from app.infrastructure.deepseek import Completion


class FakeProvider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, system, user, *, max_tokens, temperature=0.3):
        self.calls.append((system, user, max_tokens, temperature))
        return self.replies.pop(0)

    def complete_once(self, system, user, *, max_tokens, temperature=0.3):
        self.calls.append((system, user, max_tokens, temperature))
        return self.replies.pop(0)


def test_tracking_provider_counts_every_call_and_notifies_cumulative_usage():
    seen = []
    tracker = TokenUsageTracker(
        on_change=lambda usage: seen.append(
            (usage.prompt_tokens, usage.completion_tokens)
        )
    )
    inner = FakeProvider(
        [Completion("a", 10, 5), Completion("b", 20, 7)]
    )
    provider = TrackingProvider(inner, tracker)

    assert provider.complete("s1", "u1", max_tokens=100).text == "a"
    assert provider.complete("s2", "u2", max_tokens=200, temperature=0.0).text == "b"

    assert (tracker.prompt_tokens, tracker.completion_tokens) == (30, 12)
    assert tracker.total_tokens == 42
    assert seen == [(10, 5), (30, 12)]
    assert inner.calls[1] == ("s2", "u2", 200, 0.0)


def test_tracking_provider_passes_through_complete_once():
    tracker = TokenUsageTracker()
    provider = TrackingProvider(
        FakeProvider([Completion("single", 3, 2)]),
        tracker,
    )

    assert provider.complete_once("s", "u", max_tokens=8).text == "single"
    assert tracker.total_tokens == 5
