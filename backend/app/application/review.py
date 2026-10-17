"""第二个 agent：成稿之后对照素材审一遍，专门盯「漏」和「编」。

写稿那一步的模型有个天然毛病：它只顾把文章写顺，不太回头核对素材。这里再用一次
模型，换一副眼光、换一套要求，只回答两个问题：

1. 素材里讲了、稿子里没影的重要内容（漏）；
2. 稿子里有、素材里找不到依据的说法（编）。

有问题就让它按问题清单改一版，改完做一次保守校验：明显缩水就当它顺手删了内容，
宁可留原稿——质量门不该把稿子改坏。审稿这一步整个失败（额度、网络、格式）时也
一样：稿子照出，只把「这次没审成」记下来。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, replace

from app.application.summary_text import missing_sections, strip_code_fence
from app.domain.summary_options import SummaryOptions
from app.domain.summary_prompt import build_review_prompt, build_review_repair_prompt

# 审稿结论里的两类问题
MISSING = "missing"
FABRICATED = "fabricated"
KIND_LABELS = {MISSING: "漏", FABRICATED: "编"}

MAX_ISSUES = 8
# 改稿后的正文至少要有原稿这个比例，否则当作「顺手删了内容」
MIN_KEEP_RATIO = 0.7
REVIEW_TOKENS = 900


@dataclass(frozen=True, slots=True)
class ReviewIssue:
    kind: str
    detail: str

    @property
    def line(self) -> str:
        return f"{KIND_LABELS.get(self.kind, self.kind)}：{self.detail}"


@dataclass(frozen=True, slots=True)
class ReviewVerdict:
    passed: bool
    issues: tuple[ReviewIssue, ...] = ()
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # False = 模型没按格式回话，这次没审出结论（按通过处理，但留个记号）
    understood: bool = True

    @property
    def note(self) -> str:
        """一句话结论，写进任务提示与总结记录里。"""

        if not self.understood:
            return "审稿没看懂模型的回复，按原稿保存"
        if self.passed:
            return "审稿通过：没发现漏内容和编造"
        return f"审稿发现 {len(self.issues)} 处问题：" + "；".join(
            issue.line for issue in self.issues
        )


_PASS = re.compile(r"^\s*(?:结论\s*[：:]\s*)?通过\s*$", re.MULTILINE)
_ISSUE_MARK = re.compile(r"^\s*结论\s*[：:]\s*有问题", re.MULTILINE)
_ISSUE = re.compile(r"^\s*[-*\u2022]?\s*(漏|编)\s*[：:]\s*(.+?)\s*$")


def parse_verdict(text: str) -> ReviewVerdict:
    """把模型回的话读成结论。

    认不出来就当通过——审稿是为了把稿子写对，不该因为一条格式没写对就卡住出稿。
    """

    issues: list[ReviewIssue] = []
    for raw in text.splitlines():
        match = _ISSUE.match(raw)
        if match is None:
            continue
        detail = match.group(2).strip()
        if detail:
            issues.append(
                ReviewIssue(
                    kind=MISSING if match.group(1) == "漏" else FABRICATED,
                    detail=detail,
                )
            )
        if len(issues) >= MAX_ISSUES:
            break

    if issues:
        return ReviewVerdict(passed=False, issues=tuple(issues))
    body = text.strip()
    if _PASS.search(body) or _ISSUE_MARK.search(body):
        return ReviewVerdict(passed=True)
    return ReviewVerdict(passed=True, understood=False)


def review_summary(
    provider,
    *,
    options: SummaryOptions,
    material: str,
    markdown: str,
    title: str | None = None,
) -> ReviewVerdict:
    """让第二个模型对照素材审一遍，返回结论（不在这里改稿）。"""

    system, user = build_review_prompt(options, material, markdown, title=title)
    completion = provider.complete(system, user, max_tokens=REVIEW_TOKENS, temperature=0.0)
    return replace(
        parse_verdict(completion.text),
        prompt_tokens=completion.prompt_tokens,
        completion_tokens=completion.completion_tokens,
    )


@dataclass(frozen=True, slots=True)
class RepairDraft:
    markdown: str
    prompt_tokens: int
    completion_tokens: int


def repair_summary(
    provider,
    *,
    options: SummaryOptions,
    markdown: str,
    issues: Sequence[ReviewIssue],
) -> RepairDraft:
    """按问题清单改一版，返回改后的完整文档。"""

    system, user = build_review_repair_prompt(markdown, [issue.line for issue in issues])
    completion = provider.complete(
        system, user, max_tokens=options.max_output_tokens, temperature=0.0
    )
    return RepairDraft(
        markdown=strip_code_fence(completion.text),
        prompt_tokens=completion.prompt_tokens,
        completion_tokens=completion.completion_tokens,
    )


def keep_repaired(original: str, repaired: str, *, sections: Sequence[str] = ()) -> bool:
    """改稿的保守校验：明显缩水、或把章节改没了，就当它偷懒，宁可用原稿。"""

    if not repaired.strip():
        return False
    original_size = len(re.sub(r"\s+", "", original))
    repaired_size = len(re.sub(r"\s+", "", repaired))
    if repaired_size < original_size * MIN_KEEP_RATIO:
        return False
    if not sections:
        return True
    return len(missing_sections(repaired, sections)) <= len(missing_sections(original, sections))
