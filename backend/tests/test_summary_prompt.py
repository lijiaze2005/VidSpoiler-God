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


def test_tone_language_and_length_lines():
    _, user = build_summary_prompt(
        _options(tone="business", language="zh-terms", detail="standard"), "稿"
    )
    assert "语气：商务正式" in user
    assert "语言：中文行文，保留原文中的专业术语" in user
    assert "篇幅：800~1500 字" in user


def test_timestamp_modes():
    assert "不要标注时间戳" in build_summary_prompt(_options(timestamps="off"), "稿")[1]
    assert "在关键结论后标注 [mm:ss]" in build_summary_prompt(_options(timestamps="key"), "稿")[1]
    assert (
        "在每一个自然段的开头标注 [mm:ss]"
        in build_summary_prompt(_options(timestamps="all"), "稿")[1]
    )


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
    _, user = build_merge_prompt(
        _options(doc_type="meeting"), ["要点一", "要点二"], title="标题"
    )
    assert "要点一" in user and "要点二" in user
    assert "## 行动项与待办" in user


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


def test_no_elements_means_plain_paragraphs():
    _, user = build_summary_prompt(_options(elements=[]), "稿")
    assert "呈现方式" not in user


def test_custom_prompt_is_appended_with_guard():
    _, user = build_summary_prompt(_options(custom_prompt="多讲许可证怎么选"), "稿")
    assert "多讲许可证怎么选" in user
    # 自定义要求不能推翻硬规则
    assert "不得编造" in user
    assert "在不违反上面的章节结构" in user
