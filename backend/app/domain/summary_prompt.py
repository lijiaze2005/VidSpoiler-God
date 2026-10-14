from __future__ import annotations

from collections.abc import Sequence

from app.domain.summary_options import SECTION_LABELS, SummaryOptions

_PERSONA = {
    "general": "你是一名擅长把长视频浓缩成结构化文档的内容编辑",
    "meeting": "你是一名专业的会议记录整理者",
    "course": "你是一名把课程讲稿整理成学习笔记的教研编辑",
    "keynote": "你是一名发布会与演讲的内容速记编辑",
    "review": "你是一名产品评测编辑",
    "shortform": "你是一名短视频口播文案编辑",
    "podcast": "你是一名播客对谈整理编辑",
    "custom": "你是一名结构化内容编辑",
}

_TONE_LABELS = {
    "neutral": "客观中立",
    "business": "商务正式",
    "plain": "通俗易懂",
    "academic": "学术严谨",
}

_TIMESTAMP_LINES = {
    "off": "时间戳：不要标注时间戳",
    "key": "时间戳：在关键结论后标注 [mm:ss]",
    "all": "时间戳：在每一个自然段的开头标注 [mm:ss]",
}

_LANGUAGE_LINES = {
    "zh": "语言：中文",
    "en": "语言：英文",
    "bilingual": "语言：中英对照，先中文后紧跟英文",
    "zh-terms": "语言：中文行文，保留原文中的专业术语",
}

_EXTRA_LINES = {
    "summary_line": "开头先给出一句话摘要，用「一句话摘要：」起头",
    "keywords": "结尾附「关键词」一行，5~8 个词，用「、」分隔",
    "mindmap": "结尾附「思维导图」一级与二级标题的 Markdown 层级大纲",
}

# 呈现方式：只影响「怎么摆」，不改变写什么
_ELEMENT_LINES = {
    "table": "呈现方式：凡是能对比的内容（方案、优缺点、数据、时间节点）都要排成 Markdown 表格，全文至少 1 张表",
    "checklist": "呈现方式：行动项与待办做成 Markdown 待办清单（- [ ]），每条末尾标 [mm:ss]",
    "metrics": "呈现方式：正文开头先给一行关键指标，例如「时长 37 分钟 · 转写 1.3 万字 · 涉及 6 个话题」",
    "glossary": "呈现方式：专有名词单独列成两列表格，列为「术语 | 一句话解释」",
    "faq": "呈现方式：结尾用「**问：**…**答：**…」的形式给出 3~5 个常见问题",
    "quotes": "呈现方式：原文金句用引用块（以 > 开头）单独成段，并在句尾标 [mm:ss]",
    "recap": "呈现方式：每个章节末尾单独一行「> 小结：…」归纳本节",
}

PREFILL_TOKEN_LIMIT = 24_000
CHUNK_TOKEN_LIMIT = 6_000
MAX_CHUNKS = 12


def _skeleton(options: SummaryOptions) -> str:
    return "\n".join(f"## {SECTION_LABELS[item]}" for item in options.sections)


def _requirement_lines(options: SummaryOptions) -> list[str]:
    low, high = options.target_words
    lines = [
        f"语气：{_TONE_LABELS[options.tone]}",
        _LANGUAGE_LINES[options.language],
        _TIMESTAMP_LINES[options.timestamps],
        f"篇幅：{low}~{high} 字",
        (
            "你要写的是「这条视频讲了什么」，成稿里只讲内容本身："
            "不要出现「转写稿」「字幕」「文字稿」「素材」「上文/下文」这类词，"
            "也不要写「视频中提到」「材料中显示」这种转述口吻——直接把内容陈述出来。"
            "反例：「转写稿中提到，许可证决定别人能拿你的代码做什么」；"
            "正例：「许可证决定别人能拿你的代码做什么」。"
        ),
        "只使用素材里出现的信息，不得编造；信息不足时写「视频未提及」",
    ]
    lines.extend(_EXTRA_LINES[item] for item in options.extras)
    lines.extend(_ELEMENT_LINES[item] for item in options.elements)
    if options.custom_prompt:
        lines.append(
            "用户补充要求（在不违反上面的章节结构与「不得编造」的前提下尽量满足）："
            f"{options.custom_prompt}"
        )
    return lines


def _body(options: SummaryOptions, *, title: str | None) -> list[str]:
    lines = [
        (
            f"{_PERSONA[options.doc_type]}。下面给出一段视频的语音内容（含时间码），"
            "它是你写作的素材：仅供你理解内容，本身不要出现在成稿里。"
        ),
        "",
        "请严格按下面的章节输出 Markdown 文档，不要增删章节，标题与顺序必须一致：",
        _skeleton(options),
        "",
        "要求：",
    ]
    lines.extend(f"- {item}" for item in _requirement_lines(options))
    lines.append("")
    if title:
        lines.extend([f"标题：{title}", ""])
    return lines


def build_summary_prompt(
    options: SummaryOptions, transcript: str, *, title: str | None = None
) -> tuple[str, str]:
    lines = _body(options, title=title)
    lines.extend(["素材（视频语音内容，仅供你理解，不要引用它的说法）：", transcript.strip()])
    return _PERSONA[options.doc_type], "\n".join(lines)


def build_digest_prompt(index: int, total: int, transcript: str) -> tuple[str, str]:
    system = "你是一名信息密度优先的内容编辑，擅长提取要点并保留原始时间码"
    user = "\n".join(
        [
            f"下面是一段视频转写稿的第 {index} 段（共 {total} 段）。",
            "请提炼这一段的要点，逐条输出，每条一行，格式为「[时间码] 要点」。",
            "要点里要保留具体数字、结论、金句与专有名词，不要概括成空话。",
            "要点直接用内容本身陈述，不要写「转写稿里说」「视频中提到」这类转述口吻。",
            "只输出要点列表，不要写引言或总结。",
            "",
            "转写稿：",
            transcript.strip(),
        ]
    )
    return system, user


def build_merge_prompt(
    options: SummaryOptions, digests: Sequence[str], *, title: str | None = None
) -> tuple[str, str]:
    lines = ["下面是同一段视频各分段的要点（已带时间码）。请把它们合并成一篇完整的文档。", ""]
    lines.extend(_body(options, title=title))
    lines.append("分段要点：")
    lines.extend(
        f"第 {index} 段：\n{digest.strip()}" for index, digest in enumerate(digests, start=1)
    )
    return _PERSONA[options.doc_type], "\n".join(lines)


def build_repair_prompt(
    options: SummaryOptions, markdown: str, missing: Sequence[str]
) -> tuple[str, str]:
    targets = "\n".join(f"## {SECTION_LABELS[item]}" for item in missing)
    lines = [
        "下面这篇文档缺少这几个章节：",
        targets,
        "",
        "请只输出缺失的章节（标题与上面完全一致），不要重复已有内容。",
        "信息不足时写「原文未提及」。",
        "",
        "已有文档：",
        markdown.strip(),
    ]
    return _PERSONA[options.doc_type], "\n".join(lines)
