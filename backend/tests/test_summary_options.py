import pytest

from app.domain.summary_options import (
    DEFAULT_ELEMENTS,
    DEFAULT_SECTIONS,
    MAX_CUSTOM_PROMPT,
    SummaryOptionsError,
    default_options,
    options_catalog,
    parse_summary_options,
)


def test_defaults_match_spec():
    options = default_options()
    # 默认最详尽：默认行为是完整保留内容
    assert options.detail == "deep"
    assert options.timestamps == "key"
    assert options.tone == "neutral"
    assert options.language == "zh"
    assert options.sections == DEFAULT_SECTIONS
    assert options.extras == ()


def test_missing_sections_fall_back_to_the_generic_skeleton():
    options = parse_summary_options({})
    assert options.sections == DEFAULT_SECTIONS
    assert options.detail == "deep"


def test_explicit_sections_win_and_keep_user_order():
    options = parse_summary_options({"sections": ["timeline", "summary", "timeline"]})
    assert options.sections == ("timeline", "summary")


def test_empty_sections_fall_back_to_defaults():
    options = parse_summary_options({"sections": []})
    assert options.sections == DEFAULT_SECTIONS


def test_unknown_ids_raise_with_field_name():
    with pytest.raises(SummaryOptionsError) as excinfo:
        parse_summary_options({"detail": "not-a-detail"})
    assert "detail" in str(excinfo.value)
    assert excinfo.value.code == "SUMMARY_OPTIONS_INVALID"
    with pytest.raises(SummaryOptionsError):
        parse_summary_options({"sections": ["summary", "not-a-section"]})


def test_document_type_is_not_an_option_any_more():
    """文档类型交给模型判断：老请求里带着 doc_type 也只是被忽略，不再报错。"""

    options = parse_summary_options({"doc_type": "meeting"})
    assert options.sections == DEFAULT_SECTIONS
    assert not hasattr(options, "doc_type")


def test_extras_allow_empty_selection():
    assert parse_summary_options({"extras": []}).extras == ()


def test_output_token_budget_grows_with_detail():
    brief = parse_summary_options({"detail": "brief"})
    standard = parse_summary_options({"detail": "standard"})
    deep = parse_summary_options({"detail": "deep"})
    assert brief.max_output_tokens < standard.max_output_tokens < deep.max_output_tokens


def test_catalog_exposes_groups_and_defaults():
    catalog = options_catalog()
    assert [group["id"] for group in catalog["groups"]] == [
        "sections",
        "elements",
        "detail",
        "timestamps",
        "tone",
        "language",
        "extras",
    ]
    assert catalog["defaults"]["sections"] == list(DEFAULT_SECTIONS)
    # 归档口径的显示名还在（总结列表、标题后缀要用）
    assert catalog["labels"]["doc_type"]["meeting"] == "会议与访谈纪要"


def test_detail_hints_carry_no_word_counts():
    """详细程度只说颗粒度：字数由模型按内容决定。"""

    catalog = options_catalog()
    detail = next(group for group in catalog["groups"] if group["id"] == "detail")
    assert all("字" not in choice["hint"] for choice in detail["choices"])
    assert [choice["label"] for choice in detail["choices"]] == [
        "一页速览",
        "标准",
        "逐段详尽",
    ]


def test_timestamps_group_is_two_level():
    """时间戳先问「显示/不显示」，开了再挑关键点还是每段都标。"""

    catalog = options_catalog()
    timestamps = next(group for group in catalog["groups"] if group["id"] == "timestamps")
    assert timestamps["nested_off"] == ["off"]
    assert [choice["id"] for choice in timestamps["choices"]] == ["off", "key", "all"]
    others = [group for group in catalog["groups"] if group["id"] != "timestamps"]
    assert all(group["nested_off"] == [] for group in others)


def test_elements_default_and_can_be_cleared():
    assert default_options().elements == DEFAULT_ELEMENTS
    # 明确传空数组 = 用户不要任何结构化呈现，这里不该回落成默认值
    assert parse_summary_options({"elements": []}).elements == ()
    assert parse_summary_options({"elements": ["table", "recap"]}).elements == (
        "table",
        "recap",
    )


def test_unknown_element_is_rejected():
    with pytest.raises(SummaryOptionsError) as excinfo:
        parse_summary_options({"elements": ["not-an-element"]})
    assert "elements" in str(excinfo.value)


def test_custom_prompt_is_trimmed_and_limited():
    assert parse_summary_options({"custom_prompt": "  重点讲许可证  "}).custom_prompt == (
        "重点讲许可证"
    )
    assert parse_summary_options({}).custom_prompt == ""
    with pytest.raises(SummaryOptionsError) as excinfo:
        parse_summary_options({"custom_prompt": "字" * (MAX_CUSTOM_PROMPT + 1)})
    assert "补充要求" in str(excinfo.value)


def test_catalog_lists_elements_group():
    catalog = options_catalog()
    ids = [group["id"] for group in catalog["groups"]]
    assert "elements" in ids
    assert catalog["defaults"]["elements"] == list(DEFAULT_ELEMENTS)
    assert catalog["labels"]["elements"]["table"] == "数据表 / 对比表"
