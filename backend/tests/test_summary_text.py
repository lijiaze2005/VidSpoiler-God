from app.application.summary_text import (
    estimate_tokens,
    is_too_short,
    markdown_to_html,
    missing_sections,
    split_transcript,
    strip_code_fence,
    transcript_with_timecodes,
)


def test_estimate_tokens_counts_cjk_heavier():
    assert estimate_tokens("中文" * 100) > estimate_tokens("ab" * 100)
    assert estimate_tokens("") == 0


def test_transcript_with_timecodes_formats_mmss():
    text = transcript_with_timecodes([(0, "开场"), (65_000, "重点"), (None, "无时间码")])
    assert "[00:00] 开场" in text
    assert "[01:05] 重点" in text
    assert "无时间码" in text


def test_split_transcript_respects_limit_and_keeps_every_line():
    lines = [f"[00:{index:02d}] " + "内容" * 200 for index in range(10)]
    text = "\n".join(lines)
    chunks = split_transcript(text, limit=300, max_chunks=12)
    assert len(chunks) > 1
    assert all(estimate_tokens(chunk) <= 600 for chunk in chunks)
    assert "\n".join(chunks).count("[00:") == text.count("[00:")


def test_split_transcript_never_cuts_inside_a_line():
    text = "[00:00] " + "很长的句子" * 500
    assert len(split_transcript(text, limit=100, max_chunks=12)) == 1


def test_split_transcript_merges_when_over_max_chunks():
    text = "\n".join("内容" * 50 for _ in range(40))
    assert len(split_transcript(text, limit=10, max_chunks=6)) <= 6


def test_strip_code_fence_removes_wrapping():
    assert strip_code_fence("```markdown\n## 标题\n正文\n```") == "## 标题\n正文"
    assert strip_code_fence("## 标题") == "## 标题"


def test_missing_sections_matches_heading_levels():
    body = "## 一句话摘要\n内容\n### 核心观点\n内容"
    assert missing_sections(body, ["summary", "points", "takeaway"]) == ["takeaway"]


def test_is_too_short_threshold():
    assert is_too_short("短")
    assert not is_too_short("字" * 300)


def test_markdown_to_html_renders_headings_lists_tables():
    html = markdown_to_html("## 标题\n\n- 一\n- 二\n\n| A | B |\n| --- | --- |\n| 1 | 2 |")
    assert "<h2>" in html and "<ul>" in html and "<table>" in html
