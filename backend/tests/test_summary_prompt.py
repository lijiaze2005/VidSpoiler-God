from app.domain.summary_options import parse_summary_options
from app.domain.summary_prompt import (
    build_digest_prompt,
    build_merge_prompt,
    build_repair_prompt,
    build_summary_prompt,
)


def _options(**overrides):
    return parse_summary_options(overrides)


def test_sections_follow_user_order():
    _, user = build_summary_prompt(
        _options(sections=["takeaway", "summary"]), "转写稿", title="标题"
    )
    assert user.index("## 总结与启发") < user.index("## 一句话摘要")
    assert "标题：标题" in user
    assert user.rstrip().endswith("转写稿")


def test_tone_language_and_detail_lines():
    _, user = build_summary_prompt(
        _options(tone="business", language="zh-terms", detail="standard"), "稿"
    )
    assert "语气：商务正式" in user
    assert "语言：中文行文，保留原文中的专业术语" in user
    assert "详细程度：标准" in user
    # 不再规定具体字数：写多长由模型按内容决定
    assert "篇幅" not in user
    assert "800~1500" not in user


def test_prompt_asks_the_model_to_judge_the_document_type():
    system, user = build_summary_prompt(_options(), "稿")
    assert "会议与访谈纪要" in user and "课程教学笔记" in user
    assert "自己判断这条视频属于哪一类" in user
    # 归档标记：模型要在第一行回一个机器可读的类型
    assert "类型：<id>" in user
    assert "meeting" in user and "course" in user
    # 没有文档类型可挑之后，人格是通用的那一句
    assert system == "你是一名擅长把长视频浓缩成结构化文档的内容编辑"


def test_layout_rules_are_included_and_win_conflicts():
    """用户给的《通用快速阅读文档排版规则》要整段进提示词，并且说明优先级更高。"""

    _, user = build_summary_prompt(_options(), "稿")
    assert "# 通用快速阅读文档排版规则" in user
    assert "默认完整留存所有内容，禁止任何形式的信息削减" in user
    assert "禁止为追求排版简洁而删减原文细节" in user
    # 六类文体的适配规则都在
    for genre in ("访谈类", "科普知识类", "会议纪要类", "产品评测解读类", "短视频口播稿类"):
        assert genre in user
    # 冲突说明：排版规则优先，但用户勾的章节骨架不能被合并掉
    assert "与上面的要求冲突时以它为准" in user
    assert "不要为了凑模块数而合并或删除用户勾的章节" in user
    # 文档是 Markdown：字体字号这些交给排版器，别自己写 HTML
    assert "字体、字号、行高、页边距、颜色由排版器统一处理" in user


def test_detail_level_overrides_the_keep_everything_rule():
    """详略程度由用户选：默认档才要求一条不落，简档允许按用户要求压缩。"""

    deep = build_summary_prompt(_options(detail="deep"), "稿")[1]
    assert "逐段详尽（默认档）" in deep
    assert "信息一条都不能少" in deep

    brief = build_summary_prompt(_options(detail="brief"), "稿")[1]
    assert "一页速览" in brief
    assert "优先于排版规则里的「完整保留」" in brief
    assert "可以省" in brief

    standard = build_summary_prompt(_options(detail="standard"), "稿")[1]
    assert "优先于「完整保留」" in standard
    # 三档都不再规定字数
    for user in (deep, brief, standard):
        assert "篇幅：" not in user


def test_layout_rules_defer_to_the_detail_level():
    """排版规则里的「完整保留」要明确让位给用户选的详略档。"""

    _, user = build_summary_prompt(_options(detail="standard"), "稿")
    assert "「完整保留所有信息」按下面这条执行" in user
    assert "逐段详尽才要求一条不落" in user
    assert "优先保住事实、数据、结论与限定条件" in user


def test_timestamp_modes():
    off = build_summary_prompt(_options(timestamps="off"), "稿")[1]
    assert "一处都不标" in off
    # 不显示这一档要压得住元素里那些「标 [mm:ss]」的要求
    assert off.count("这一条优先于后面所有提到 [mm:ss] 的要求") == 1

    key = build_summary_prompt(_options(timestamps="key"), "稿")[1]
    assert "克制使用" in key
    assert "同一个小节最多标 1~2 处" in key
    assert "宁可少标，也不要每行都挂 [mm:ss]" in key

    every = build_summary_prompt(_options(timestamps="all"), "稿")[1]
    assert "每个自然段开头标一处 [mm:ss]" in every
    assert "一段只标一次" in every


def test_extras_add_instruction_lines():
    _, user = build_summary_prompt(_options(extras=["keywords", "mindmap"]), "稿")
    assert "关键词" in user
    assert "思维导图" in user


def test_prompt_forbids_fabrication():
    _, user = build_summary_prompt(_options(), "稿")
    assert "不得编造" in user
    assert "视频未提及" in user


def test_prompt_forbids_talking_about_the_transcript():
    """成稿是在讲视频内容，不是讲「转写稿」本身。"""

    _, user = build_summary_prompt(_options(), "稿")
    assert "不要出现「转写稿」" in user
    assert "正例" in user
    _, digest = build_digest_prompt(1, 2, "稿")
    assert "不要写「转写稿里说」" in digest


def test_digest_prompt_counts_and_keeps_timecodes():
    system, user = build_digest_prompt(2, 5, "[00:10] 内容")
    assert "第 2 段" in user and "共 5 段" in user
    assert "时间码" in system or "时间码" in user


def test_merge_prompt_contains_digests_and_skeleton():
    _, user = build_merge_prompt(_options(), ["要点一", "要点二"], title="标题")
    assert "要点一" in user and "要点二" in user
    assert "## 一句话摘要" in user and "## 核心观点" in user
    # 长文走的「分段提要 → 汇总」这条路，最后成文时同样要带上排版规则
    assert "# 通用快速阅读文档排版规则" in user


def test_repair_prompt_lists_missing_sections():
    _, user = build_repair_prompt(
        _options(sections=["summary", "points"]), "## 核心观点\n内容", ["summary"]
    )
    assert "## 一句话摘要" in user
    assert "只输出缺失的章节" in user


def test_element_lines_are_rendered():
    options = _options(elements=["table", "faq", "checklist"])
    _, user = build_summary_prompt(options, "稿")
    assert "至少 1 张表" in user
    assert "常见问题" in user
    assert "- [ ]" in user
    # 默认（只标关键点）时，元素里该提的时间戳照提
    assert "每条末尾标 [mm:ss]" in user


def test_timestamps_off_strips_element_timestamp_demands():
    """选了「不显示」，元素里那些「标 [mm:ss]」的要求也要跟着消失。"""

    user = build_summary_prompt(
        _options(elements=["checklist", "quotes"], timestamps="off"), "稿"
    )[1]
    assert "- [ ]" in user and "引用块" in user
    # 时间戳那一行之外，不该再出现要求标注时间戳的字样
    assert "每条末尾标 [mm:ss]" not in user
    assert "并在句尾标 [mm:ss]" not in user


def test_no_elements_means_plain_paragraphs():
    _, user = build_summary_prompt(_options(elements=[]), "稿")
    assert "呈现方式" not in user


def test_custom_prompt_is_appended_with_guard():
    _, user = build_summary_prompt(_options(custom_prompt="多讲许可证怎么选"), "稿")
    assert "多讲许可证怎么选" in user
    # 自定义要求不能推翻硬规则
    assert "不得编造" in user
    assert "在不违反上面的章节结构" in user
