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
    assert options.doc_type == "general"
    assert options.detail == "standard"
    assert options.timestamps == "key"
    assert options.tone == "neutral"
    assert options.language == "zh"
    assert options.sections == DEFAULT_SECTIONS["general"]
    assert options.extras == ()


def test_missing_fields_fall_back_and_type_switches_skeleton():
    options = parse_summary_options({"doc_type": "meeting"})
    assert options.sections == DEFAULT_SECTIONS["meeting"]
    assert options.detail == "standard"


def test_explicit_sections_win_and_keep_user_order():
    options = parse_summary_options(
        {"doc_type": "meeting", "sections": ["timeline", "summary", "timeline"]}
    )
    assert options.sections == ("timeline", "summary")


def test_empty_sections_fall_back_to_defaults():
    options = parse_summary_options({"doc_type": "course", "sections": []})
    assert options.sections == DEFAULT_SECTIONS["course"]


def test_unknown_ids_raise_with_field_name():
    with pytest.raises(SummaryOptionsError) as excinfo:
        parse_summary_options({"doc_type": "not-a-type"})
    assert "doc_type" in str(excinfo.value)
    assert excinfo.value.code == "SUMMARY_OPTIONS_INVALID"
    with pytest.raises(SummaryOptionsError):
        parse_summary_options({"sections": ["summary", "not-a-section"]})


def test_extras_allow_empty_selection():
    assert parse_summary_options({"extras": []}).extras == ()


def test_length_and_token_budgets_grow_with_detail():
    brief = parse_summary_options({"detail": "brief"})
    standard = parse_summary_options({"detail": "standard"})
    deep = parse_summary_options({"detail": "deep"})
    assert brief.target_words[1] < standard.target_words[1] < deep.target_words[1]
    assert brief.max_output_tokens < standard.max_output_tokens < deep.max_output_tokens


def test_catalog_exposes_groups_and_defaults():
    catalog = options_catalog()
    assert [group["id"] for group in catalog["groups"]] == [
        "doc_type",
        "sections",
        "elements",
        "detail",
        "timestamps",
        "tone",
        "language",
        "extras",
    ]
    assert catalog["defaults"]["doc_type"] == "general"
    assert catalog["default_sections"]["general"] == list(DEFAULT_SECTIONS["general"])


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
