from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class OptionChoice:
    id: str
    label: str
    hint: str = ""


@dataclass(frozen=True, slots=True)
class OptionGroup:
    id: str
    label: str
    kind: str  # "single" | "multi"
    choices: tuple[OptionChoice, ...]
    default: tuple[str, ...]
    # 两级选择：这里列的取值算「关」，其余取值算「开」；开了之后再挑具体档位。
    # 目前只有时间戳用得上（不显示 → 选了显示才问标关键点还是每段都标）。
    nested_off: tuple[str, ...] = ()


# 文档类型不再让用户选：模型读完内容自己判断，判断结果用来把握写法方向，
# 也作为总结的归档口径（列表里的类型列、标题后缀、导出抬头）。
DOC_TYPES = (
    OptionChoice("general", "通用视频摘要"),
    OptionChoice("meeting", "会议与访谈纪要", "会按议题整理，并提炼行动项"),
    OptionChoice("course", "课程教学笔记", "保留知识点与案例细节"),
    OptionChoice("keynote", "演讲发布会速览"),
    OptionChoice("review", "产品评测解读"),
    OptionChoice("shortform", "短视频口播整理"),
    OptionChoice("podcast", "播客对谈整理"),
)

SECTIONS = (
    OptionChoice("summary", "一句话摘要"),
    OptionChoice("background", "背景介绍"),
    OptionChoice("timeline", "时间轴"),
    OptionChoice("points", "核心观点"),
    OptionChoice("evidence", "论据与数据"),
    OptionChoice("quote", "金句引用"),
    OptionChoice("cases", "案例细节"),
    OptionChoice("actions", "行动项与待办"),
    OptionChoice("glossary", "名词解释"),
    OptionChoice("faq", "常见问题"),
    OptionChoice("takeaway", "总结与启发"),
)

# 详细程度是用户的选择：默认档（逐段详尽）完整保留，简档按用户要求压缩；
# 都不规定具体字数——写多长交给模型按内容决定
DETAILS = (
    OptionChoice("brief", "一页速览", "只留主干结论，细节可省"),
    OptionChoice("standard", "标准", "保留主要内容与关键细节"),
    OptionChoice("deep", "逐段详尽", "信息一条不落（默认）"),
)

TIMESTAMPS = (
    OptionChoice("off", "不显示"),
    OptionChoice("key", "只标关键点", "在关键结论后标 [mm:ss]"),
    OptionChoice("all", "每段都标"),
)

TONES = (
    OptionChoice("neutral", "客观中立"),
    OptionChoice("business", "商务正式"),
    OptionChoice("plain", "通俗易懂"),
    OptionChoice("academic", "学术严谨"),
)

LANGUAGES = (
    OptionChoice("zh", "中文"),
    OptionChoice("en", "英文"),
    OptionChoice("bilingual", "中英对照"),
    OptionChoice("zh-terms", "中文行文但保留原文术语"),
)

EXTRAS = (
    OptionChoice("summary_line", "一句话摘要"),
    OptionChoice("keywords", "关键词标签"),
    OptionChoice("mindmap", "思维导图大纲", "Markdown 层级"),
)

# 「呈现方式」和上面的章节积木是两件事：章节决定写什么，这里决定怎么摆。
# 一个都不勾就是纯段落，勾了才用上表格、清单这类结构化形式。
ELEMENTS = (
    OptionChoice("table", "数据表 / 对比表", "凡是能对比的内容都排成表格"),
    OptionChoice("checklist", "待办清单", "行动项做成可勾选清单"),
    OptionChoice("metrics", "关键指标", "开头列出时长、字数、话题数这类数字"),
    OptionChoice("glossary", "术语表", "专有名词单独成表"),
    OptionChoice("faq", "常见问答", "把「为什么/怎么选」整理成问答"),
    OptionChoice("quotes", "金句卡", "原话用引用块单独成段，保留时间码"),
    OptionChoice("recap", "章节小结", "每节末尾一句话归纳"),
)

# 默认按用户要求勾上这几项，其余留给用户自己加
DEFAULT_ELEMENTS = ("table", "glossary", "faq", "quotes", "recap")
MAX_CUSTOM_PROMPT = 500

# 没有文档类型可挑之后，默认章节就是通用这一套；在乎的人自己去「章节积木」里勾
DEFAULT_SECTIONS = ("summary", "background", "points", "takeaway")

SUMMARY_OPTION_GROUPS = (
    OptionGroup("sections", "章节积木", "multi", SECTIONS, DEFAULT_SECTIONS),
    OptionGroup("elements", "呈现方式", "multi", ELEMENTS, DEFAULT_ELEMENTS),
    # 默认最详尽：默认行为是「完整保留全部内容」，用户想短可以自己往下选
    OptionGroup("detail", "详细程度", "single", DETAILS, ("deep",)),
    OptionGroup(
        "timestamps",
        "时间戳",
        "single",
        TIMESTAMPS,
        ("key",),
        nested_off=("off",),
    ),
    OptionGroup("tone", "语气风格", "single", TONES, ("neutral",)),
    OptionGroup("language", "输出语言", "single", LANGUAGES, ("zh",)),
    OptionGroup("extras", "附加产出", "multi", EXTRAS, ()),
)

SECTION_LABELS = {choice.id: choice.label for choice in SECTIONS}
ELEMENT_LABELS = {choice.id: choice.label for choice in ELEMENTS}
DOC_TYPE_LABELS = {choice.id: choice.label for choice in DOC_TYPES}
# 输出 token 上限是防跑飞的技术护栏，不是给模型的字数要求
_OUTPUT_TOKENS = {"brief": 1500, "standard": 4000, "deep": 8000}


class SummaryOptionsError(ValueError):
    code = "SUMMARY_OPTIONS_INVALID"


@dataclass(frozen=True, slots=True)
class SummaryOptions:
    sections: tuple[str, ...]
    elements: tuple[str, ...]
    detail: str
    timestamps: str
    tone: str
    language: str
    extras: tuple[str, ...]
    # 用户自己填的补充要求（可选）：用来指导模型，但不能推翻结构要求
    custom_prompt: str = ""

    @property
    def max_output_tokens(self) -> int:
        return _OUTPUT_TOKENS[self.detail]

    def as_dict(self) -> dict[str, object]:
        return {
            "sections": list(self.sections),
            "elements": list(self.elements),
            "detail": self.detail,
            "timestamps": self.timestamps,
            "tone": self.tone,
            "language": self.language,
            "extras": list(self.extras),
            "custom_prompt": self.custom_prompt,
        }


def _group(group_id: str) -> OptionGroup:
    for group in SUMMARY_OPTION_GROUPS:
        if group.id == group_id:
            return group
    raise KeyError(group_id)


def _single_value(payload: Mapping[str, object], group_id: str) -> str:
    group = _group(group_id)
    raw = payload.get(group_id)
    if raw is None:
        return group.default[0]
    if not isinstance(raw, str):
        raise SummaryOptionsError(f"{group_id} 必须是字符串")
    if raw not in {choice.id for choice in group.choices}:
        raise SummaryOptionsError(f"{group_id} 取值不支持：{raw}")
    return raw


def _multi_values(payload: Mapping[str, object], group_id: str) -> tuple[str, ...]:
    group = _group(group_id)
    raw = payload.get(group_id)
    if raw is None:
        return group.default
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise SummaryOptionsError(f"{group_id} 必须是数组")
    allowed = {choice.id for choice in group.choices}
    values: list[str] = []
    for item in raw:
        if not isinstance(item, str) or item not in allowed:
            raise SummaryOptionsError(f"{group_id} 取值不支持：{item}")
        if item not in values:
            values.append(item)
    return tuple(values)


def parse_summary_options(payload: Mapping[str, object] | None) -> SummaryOptions:
    data: Mapping[str, object] = payload or {}
    # 没给章节就用通用骨架；给了但被清空也回落，避免生成一篇空文档
    sections = (
        _multi_values(data, "sections") if data.get("sections") is not None else ()
    ) or DEFAULT_SECTIONS
    # 呈现方式可以全不选（那就是纯段落），所以这里不做回落
    elements = (
        _multi_values(data, "elements")
        if data.get("elements") is not None
        else DEFAULT_ELEMENTS
    )
    return SummaryOptions(
        sections=sections,
        elements=elements,
        detail=_single_value(data, "detail"),
        timestamps=_single_value(data, "timestamps"),
        tone=_single_value(data, "tone"),
        language=_single_value(data, "language"),
        extras=_multi_values(data, "extras"),
        custom_prompt=_custom_prompt(data),
    )


def _custom_prompt(data: Mapping[str, object]) -> str:
    raw = data.get("custom_prompt")
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise SummaryOptionsError("custom_prompt 必须是字符串")
    text = raw.strip()
    if len(text) > MAX_CUSTOM_PROMPT:
        raise SummaryOptionsError(f"补充要求最多 {MAX_CUSTOM_PROMPT} 个字")
    return text


def default_options() -> SummaryOptions:
    return parse_summary_options(None)


def options_catalog() -> dict[str, object]:
    return {
        "groups": [
            {
                "id": group.id,
                "label": group.label,
                "kind": group.kind,
                "choices": [
                    {"id": choice.id, "label": choice.label, "hint": choice.hint}
                    for choice in group.choices
                ],
                "default": list(group.default),
                # 非空表示这一组是两级选择：这些取值算「关」，其余算「开」
                "nested_off": list(group.nested_off),
            }
            for group in SUMMARY_OPTION_GROUPS
        ],
        "defaults": {
            group.id: group.default[0] if group.kind == "single" else list(group.default)
            for group in SUMMARY_OPTION_GROUPS
        },
        "labels": {
            # 文档类型由模型判断，这里只做「归档口径」的显示名
            "doc_type": DOC_TYPE_LABELS,
            "sections": SECTION_LABELS,
            "elements": ELEMENT_LABELS,
        },
    }
