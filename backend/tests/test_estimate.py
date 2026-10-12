from app.application.estimate import EstimateBook, estimate_summary_tokens
from app.domain.summary_options import parse_summary_options


def test_estimate_book_cold_start_uses_constants():
    estimate = EstimateBook.empty().for_file(600.0)
    assert estimate.download == 0.0
    assert estimate.convert > 0
    assert estimate.transcribe > 0
    assert estimate.total == (
        estimate.download
        + estimate.convert
        + estimate.transcribe
        + estimate.summarize
        + estimate.queue
    )


def test_history_medians_replace_constants():
    book = EstimateBook(download={"bilibili": 30.0}, transcribe={"sensevoice-small": 0.5})
    estimate = book.for_link("bilibili", duration_seconds=600.0, model_id="sensevoice-small")
    assert estimate.download == 30.0
    assert abs(estimate.transcribe - 300.0) < 1.0


def test_unknown_platform_uses_conservative_default():
    book = EstimateBook.empty()
    known = book.for_link("bilibili", duration_seconds=300.0)
    unknown = book.for_link("wechat", duration_seconds=300.0)
    assert unknown.download > known.download


def test_range_dict_widens_totals():
    estimate = EstimateBook.empty().for_link("bilibili", duration_seconds=300.0)
    payload = estimate.as_dict()
    assert payload["total_high_seconds"] > payload["total_seconds"]


def test_queue_seconds_are_summed_in():
    estimate = EstimateBook.empty().for_link(
        "bilibili", duration_seconds=300.0, queue_seconds=120.0
    )
    assert estimate.queue == 120.0
    assert estimate.total >= 120.0


def test_estimate_summary_tokens_includes_output_budget():
    options = parse_summary_options({"detail": "deep"})
    tokens = estimate_summary_tokens("字" * 1000, options)
    assert tokens >= options.max_output_tokens


def test_summary_seconds_grow_with_text():
    book = EstimateBook.empty()
    assert book.summary_for(1_000) < book.summary_for(200_000)
