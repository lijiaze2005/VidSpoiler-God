"""获取阶段的决策循环：策略（fetch_agent）与工具箱的测试。

这一段以前是写死在 worker._extract_link 里的一串 if，现在拆成「策略 + 工具箱」，
所以策略可以脱离网络单独断言：给一个状态，看它挑哪个动作、最后报什么错。
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from app.application import fetch_agent
from app.application import worker as worker_module
from app.application.fetch_agent import FetchState
from app.application.services import create_job
from app.application.worker import LocalWorker
from app.domain import JobStage, MediaInfo, TranscriptChunk
from app.infrastructure import fallback_api
from app.infrastructure.credential_store import CredentialError
from app.infrastructure.database import SessionLocal, init_database
from app.infrastructure.model_catalog import require_spec
from app.infrastructure.models import Document, Job, utcnow
from app.infrastructure.platform_media import PlatformError
from app.schemas import JobCreate


def stub_engine(monkeypatch, spec_id: str) -> None:
    """跳过真实的模型/依赖检查，直接返回指定模型规格。"""

    spec = require_spec(spec_id)
    monkeypatch.setattr(
        worker_module,
        "ensure_engine_ready",
        lambda _engine, _label: (spec, Path(".")),
    )


@pytest.fixture(autouse=True)
def allow_short_transcripts(monkeypatch):
    """这些用例只关心获取链路，用一小段文案就够。"""

    monkeypatch.setattr(LocalWorker, "MIN_SUMMARY_CHARS", 0)


def _state(**overrides) -> FetchState:
    payload: dict[str, object] = {"platform": "xiaohongshu", "credential_needed": True}
    payload.update(overrides)
    return FetchState(**payload)


def _fallback_media() -> fallback_api.FallbackMedia:
    return fallback_api.FallbackMedia(title="兜底标题", url="https://cdn.example/v.mp4")


def _toolbox(**handlers) -> fetch_agent.Toolbox:
    """把几个假实现配到工具清单上，组成一个最小工具箱。"""

    return fetch_agent.toolbox_for(handlers)


def _resolved(state: FetchState, platform: str = "xiaohongshu") -> FetchState:
    """把状态推到「凭据读过、作品信息拿到了」。"""

    state.credential_tried = True
    state.resolve_attempts = 1
    state.info = MediaInfo(title="视频", platform=platform)
    return state


# —— 策略：正常路径 ——


def test_happy_path_reads_credential_then_resolves_then_downloads() -> None:
    state = _state()

    assert fetch_agent.choose(state) == fetch_agent.CREDENTIAL
    state.credential_tried = True
    assert fetch_agent.choose(state) == fetch_agent.RESOLVE
    _resolved(state)
    assert fetch_agent.choose(state) == fetch_agent.DOWNLOAD
    state.media = Path("audio.mp4")
    assert fetch_agent.choose(state) is None


def test_platforms_without_credentials_skip_the_credential_step() -> None:
    state = _state(platform="kuaishou", credential_needed=False)

    assert fetch_agent.choose(state) == fetch_agent.RESOLVE


def test_subtitles_are_preferred_over_downloading() -> None:
    state = _resolved(
        _state(platform="bilibili", prefers_subtitles=True, platform_has_subtitles=True),
        platform="bilibili",
    )

    assert fetch_agent.choose(state) == fetch_agent.SUBTITLE_API
    state.subtitle_attempts = 1  # 平台接口没拿到
    assert fetch_agent.choose(state) == fetch_agent.SUBTITLE_YTDLP
    state.subtitle_attempts = 2  # 下载器也没拿到
    assert fetch_agent.choose(state) == fetch_agent.DOWNLOAD
    state.chunks = [TranscriptChunk(0, 1000, "字幕")]
    assert fetch_agent.choose(state) is None


def test_subtitle_hit_ends_the_loop_without_downloading() -> None:
    state = _resolved(
        _state(platform="bilibili", prefers_subtitles=True, platform_has_subtitles=True),
        platform="bilibili",
    )
    state.chunks = [TranscriptChunk(0, 1000, "AI 字幕")]

    assert fetch_agent.choose(state) is None


def test_subtitle_switch_off_goes_straight_to_audio() -> None:
    state = _resolved(_state(platform="bilibili", platform_has_subtitles=True), platform="bilibili")

    assert fetch_agent.choose(state) == fetch_agent.DOWNLOAD


# —— 策略：失败与换招 ——


def test_resolve_failure_without_key_ends_with_the_original_error() -> None:
    state = _state()
    state.credential_tried = True
    state.resolve_attempts = 1
    original = PlatformError("小红书处理失败：触发了风控拦截")
    state.resolve_error = original

    assert fetch_agent.choose(state) is None
    outcome = fetch_agent.finish(state, label="小红书")
    assert outcome.error is original  # 原样抛出：错误码与文案都不动
    assert outcome.error.code == "PLATFORM_ERROR"


def test_resolve_failure_with_key_falls_back() -> None:
    state = _state(has_fallback_key=True)
    state.credential_tried = True
    state.resolve_attempts = 1
    state.resolve_error = PlatformError("小红书处理失败：触发了风控拦截")

    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_RESOLVE
    state.fallback_resolve_count = 1
    state.fallback_media = _fallback_media()
    state.info = MediaInfo(title="兜底标题", platform="xiaohongshu")
    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_DOWNLOAD
    state.media = Path("audio.mp4")
    assert fetch_agent.choose(state) is None


def test_missing_credential_with_key_skips_local_resolve() -> None:
    state = _state(platform="douyin", has_fallback_key=True)
    state.credential_tried = True
    state.credential_error = CredentialError("抖音需要访问凭据才能解析")

    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_RESOLVE


def test_missing_credential_without_key_keeps_cookie_error() -> None:
    state = _state(platform="douyin")
    state.credential_tried = True
    original = CredentialError("抖音需要访问凭据才能解析")
    state.credential_error = original

    assert fetch_agent.choose(state) is None
    assert fetch_agent.finish(state, label="抖音").error is original


def test_failed_download_is_retried_once_then_uses_fallback() -> None:
    state = _resolved(_state(has_fallback_key=True))

    assert fetch_agent.choose(state) == fetch_agent.DOWNLOAD
    state.download_attempts = 1
    # 风控是概率性的：第一次没下来，先原地再试一次，不急着换路
    assert fetch_agent.choose(state) == fetch_agent.DOWNLOAD
    state.download_attempts = 2
    state.download_error = PlatformError("下载小红书视频失败，请稍后重试")
    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_RESOLVE


def test_failed_download_without_key_stops_after_the_retry() -> None:
    state = _resolved(_state())
    state.download_attempts = 2
    original = PlatformError("下载小红书视频失败，请稍后重试")
    state.download_error = original

    assert fetch_agent.choose(state) is None
    assert fetch_agent.finish(state, label="小红书").error is original


def test_expired_fallback_link_is_resolved_again() -> None:
    """兜底直链带时效签名：下载失败时重新解析一条新的，而不是直接放弃。"""

    state = _resolved(_state(has_fallback_key=True))
    state.download_attempts = 2
    state.download_error = PlatformError("下载小红书视频失败，请稍后重试")
    state.fallback_media = _fallback_media()
    state.fallback_resolve_count = 1

    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_DOWNLOAD
    state.fallback_download_attempts = 1
    state.fallback_download_error = PlatformError("直链已过期")
    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_RESOLVE
    state.fallback_resolve_count = 2
    # 兜底解析也试到头了：换一个网关端点再要一次
    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_ALT
    state.fallback_alt_tried = True
    assert fetch_agent.choose(state) is None


def test_merged_failure_keeps_the_primary_error_code() -> None:
    state = _state(platform="douyin", has_fallback_key=True)
    state.credential_tried = True
    state.credential_error = CredentialError("抖音需要访问凭据才能解析")
    state.fallback_resolve_count = 1
    state.fallback_error = fallback_api.FallbackError("API Key 无效")

    error = fetch_agent.failure(state, label="抖音")

    # 错误码沿用主链路那条：前端据此继续引导用户去配凭据
    assert isinstance(error, CredentialError)
    assert "兜底解析也没成功" in str(error)
    assert "API Key 无效" in str(error)


def test_wechat_without_key_reports_an_actionable_error() -> None:
    state = _state(platform="wechat", fallback_only=True, credential_needed=False)

    assert fetch_agent.choose(state) is None
    error = fetch_agent.failure(state, label="视频号")
    assert isinstance(error, PlatformError)
    assert "视频号" in str(error)
    assert "API Key" in str(error)


def test_wechat_with_key_resolves_and_downloads_through_fallback() -> None:
    state = _state(
        platform="wechat",
        fallback_only=True,
        credential_needed=False,
        has_fallback_key=True,
    )

    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_RESOLVE
    state.fallback_resolve_count = 1
    state.fallback_media = _fallback_media()
    state.info = MediaInfo(title="兜底标题", platform="wechat")
    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_DOWNLOAD


def test_attempts_are_described_in_plain_words() -> None:
    state = _state()
    state.attempts = [fetch_agent.RESOLVE, fetch_agent.FALLBACK_RESOLVE]

    assert fetch_agent.describe_attempts(state) == "本机解析、兜底解析"


# —— 循环骨架 ——


def test_run_executes_actions_in_the_order_the_policy_picks() -> None:
    state = _state()
    seen: list[str] = []

    def credential(_state: FetchState) -> None:
        seen.append(fetch_agent.CREDENTIAL)
        _state.credential_tried = True

    def resolve(_state: FetchState) -> None:
        seen.append(fetch_agent.RESOLVE)
        _state.resolve_attempts = 1
        _state.info = MediaInfo(title="视频", platform="xiaohongshu")

    def download(_state: FetchState) -> None:
        seen.append(fetch_agent.DOWNLOAD)
        _state.media = Path("audio.mp4")

    fetch_agent.run(
        state,
        _toolbox(credential=credential, resolve=resolve, download=download),
    )

    assert seen == [fetch_agent.CREDENTIAL, fetch_agent.RESOLVE, fetch_agent.DOWNLOAD]
    assert state.done is True


def test_run_stops_at_the_step_limit() -> None:
    """动作解决不了问题时，循环不会无限转下去。"""

    state = _state()
    calls = {"count": 0}

    def stuck(_state: FetchState) -> None:
        calls["count"] += 1  # 什么都没推进

    fetch_agent.run(state, _toolbox(credential=stuck), max_steps=3)

    assert calls["count"] == 3


def test_run_rejects_an_action_that_is_not_registered() -> None:
    with pytest.raises(KeyError):
        fetch_agent.run(_state(), _toolbox())


# —— 工具层：清单说清「叫什么、干什么、什么时候值得用」 ——


def test_toolbox_refuses_to_start_when_an_action_has_no_implementation() -> None:
    """清单里写了的动作，worker 少实现一个就该当场报错，而不是等任务走到那一步。"""

    with pytest.raises(KeyError, match="还没有实现"):
        fetch_agent.toolbox_for({fetch_agent.DOWNLOAD: lambda _state: None}, strict=True)


def test_every_action_has_a_complete_tool_card() -> None:
    toolbox = _toolbox(**{name: (lambda _state: None) for name in fetch_agent.ACTION_LABELS})
    catalog = {str(item["name"]): item for item in toolbox.catalog()}

    assert set(catalog) == set(fetch_agent.ACTION_LABELS)
    download = catalog[fetch_agent.DOWNLOAD]
    assert download["label"] == "下载音轨"
    # 给模型看的说明要说清「什么时候值得用」，而不是重复一遍名字
    assert "风控" in str(download["purpose"])
    assert toolbox.progress()[fetch_agent.DOWNLOAD] == 25
    assert toolbox.stages()[fetch_agent.DOWNLOAD] == JobStage.DOWNLOADING


# —— 新招数：自己取凭据、换 UA、开浏览器、换网关端点 ——


def test_missing_required_credential_is_acquired_by_itself() -> None:
    """凭据是必需的、本机又没有：先自己去取一次，而不是直接报错。"""

    state = _state(platform="douyin", credential_required=True, credential_acquire_available=True)

    assert fetch_agent.choose(state) == fetch_agent.CREDENTIAL
    state.credential_tried = True
    assert fetch_agent.choose(state) == fetch_agent.CREDENTIAL_ACQUIRE
    state.credential_acquire_tried = True
    assert fetch_agent.choose(state) == fetch_agent.RESOLVE


def test_fresh_credentials_give_the_resolve_a_second_chance() -> None:
    """刚自动拿到新凭据时，允许用新身份把解析重来一次。"""

    state = _state(platform="douyin", credential_required=True)
    state.credential_tried = True
    state.credential_acquired = True
    state.resolve_attempts = 1
    state.resolve_error = CredentialError("抖音需要访问凭据才能解析")

    assert fetch_agent.choose(state) == fetch_agent.RESOLVE


def test_resolve_recovery_gives_up_only_after_every_lever() -> None:
    """解析没成时的顺序：换 UA → 换网关端点（浏览器与自动取凭据按可用性递补）。"""

    state = _state(
        has_fallback_key=True,
        alt_ua_available=True,
        browser_resolve_available=True,
    )
    state.credential_tried = True
    state.resolve_attempts = 1
    state.resolve_error = PlatformError("小红书处理失败：触发了风控拦截")

    assert fetch_agent.choose(state) == fetch_agent.RESOLVE_ALT_UA
    state.resolve_alt_ua_tried = True
    assert fetch_agent.choose(state) == fetch_agent.BROWSER_RESOLVE
    state.browser_resolve_tried = True
    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_RESOLVE
    state.fallback_resolve_count = 1
    state.fallback_error = fallback_api.FallbackError("网关 502")
    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_ALT


def test_stuck_download_switches_the_user_agent() -> None:
    state = _resolved(_state(alt_ua_available=True, has_fallback_key=True))
    state.download_attempts = fetch_agent.MAX_DOWNLOAD_ATTEMPTS
    state.download_error = PlatformError("下载小红书视频失败，请稍后重试")

    assert fetch_agent.choose(state) == fetch_agent.DOWNLOAD_ALT_UA
    state.download_alt_ua_tried = True
    assert fetch_agent.choose(state) == fetch_agent.FALLBACK_RESOLVE


def test_credential_hint_points_at_the_connectors_page() -> None:
    """需要用户动手时，提示里要说清去哪儿、点什么。"""

    state = _state(platform="douyin", credential_required=True)
    state.credential_tried = True
    state.credential_error = CredentialError("抖音需要访问凭据才能解析")
    state.credential_acquire_tried = True
    state.credential_acquire_error = RuntimeError("没有检测到 Chrome 或 Edge")

    error = fetch_agent.failure(state, label="抖音")

    message = str(error)
    assert "抖音需要访问凭据才能解析" in message
    assert "自动获取访问权限没成功" in message
    assert "平台连接" in message and "用浏览器登录" in message
    assert isinstance(error, CredentialError)  # 错误码不变，前端引导照旧


# —— 接管：规则表没辙时交给模型 ——


def _stuck_state(**overrides) -> FetchState:
    """一个规则表已经没辙的状态：作品信息有，但下载连试两次都没成、也没配兜底。"""

    state = _resolved(_state(**overrides))
    state.download_attempts = fetch_agent.MAX_DOWNLOAD_ATTEMPTS
    state.download_error = PlatformError("下载快手视频失败，请稍后重试")
    return state


def _recorder(replies: list[str | None], calls: list[list[str]] | None = None):
    def decide(_state: FetchState, candidates: list[str]) -> str | None:
        if calls is not None:
            calls.append(list(candidates))
        return replies.pop(0) if replies else None

    return decide


def test_handover_rescues_a_dead_end() -> None:
    """规则表没辙时，模型让它再下一次——结果真成了。"""

    state = _stuck_state()
    assert fetch_agent.choose(state) is None  # 先确认：规则表确实没招了
    tried: list[str] = []

    def download(_state: FetchState) -> None:
        tried.append(fetch_agent.DOWNLOAD)
        _state.media = Path("audio.mp4")

    fetch_agent.run(
        state,
        _toolbox(download=download),
        handover=fetch_agent.Handover(decide=_recorder([fetch_agent.DOWNLOAD])),
    )

    assert tried == [fetch_agent.DOWNLOAD]
    assert state.done is True
    assert state.handover_used is True
    assert state.handover_steps == 1


def test_handover_gives_the_model_the_whole_toolbox() -> None:
    state = _stuck_state()
    seen: list[list[str]] = []

    fetch_agent.run(
        state,
        _toolbox(**{name: (lambda _state: None) for name in fetch_agent.ACTION_LABELS}),
        handover=fetch_agent.Handover(decide=_recorder(["none"], seen)),
        max_steps=2,
    )

    assert seen and set(seen[0]) == set(fetch_agent.ACTION_LABELS)


def test_handover_garbage_keeps_the_original_failure() -> None:
    state = _stuck_state()
    original = state.download_error

    fetch_agent.run(
        state,
        _toolbox(download=lambda _state: None),
        handover=fetch_agent.Handover(decide=_recorder(["我觉得应该去睡觉"])),
    )

    assert state.handover_steps == 0
    assert fetch_agent.finish(state, label="快手").error is original


def test_handover_that_blows_up_keeps_the_original_failure() -> None:
    state = _stuck_state()
    original = state.download_error

    def decide(_state: FetchState, _candidates: list[str]) -> str | None:
        raise RuntimeError("模型这条路断了")

    fetch_agent.run(
        state,
        _toolbox(download=lambda _state: None),
        handover=fetch_agent.Handover(decide=decide),
    )

    assert state.handover_steps == 0
    assert fetch_agent.finish(state, label="快手").error is original


def test_handover_stops_at_its_step_limit() -> None:
    """模型一直挑同一个不解决问题的动作，也不会无限转下去。"""

    state = _stuck_state()
    calls: list[list[str]] = []

    fetch_agent.run(
        state,
        _toolbox(download=lambda _state: None),
        handover=fetch_agent.Handover(
            decide=_recorder(
                [fetch_agent.DOWNLOAD] * (fetch_agent.MAX_HANDOVER_STEPS + 2), calls
            ),
            max_steps=2,
        ),
    )

    assert len(calls) == 2
    assert state.handover_steps == 2


def test_handover_does_not_fire_when_the_rules_already_have_a_move() -> None:
    state = _resolved(_state())
    calls: list[list[str]] = []

    fetch_agent.run(
        state,
        _toolbox(download=lambda _state: setattr(_state, "media", Path("a.mp4"))),
        handover=fetch_agent.Handover(decide=_recorder([], calls)),
    )

    assert calls == []
    assert state.done is True


def test_every_step_is_reported_with_its_number_and_source() -> None:
    """每一步开工前都要回调一次：第几步、做什么、是规则还是模型挑的。"""

    state = _resolved(_state())
    steps: list[fetch_agent.Step] = []

    fetch_agent.run(
        state,
        _toolbox(
            download=lambda _state: setattr(_state, "media", Path("a.mp4")),
            resolve=lambda _state: None,
        ),
        on_step=steps.append,
    )

    assert [step.action for step in steps] == [fetch_agent.DOWNLOAD]
    assert [step.index for step in steps] == [1]
    assert steps[0].label == "下载音轨"
    assert all(step.from_model is False for step in steps)


def test_steps_taken_by_the_model_are_marked() -> None:
    state = _stuck_state()
    steps: list[fetch_agent.Step] = []

    fetch_agent.run(
        state,
        _toolbox(download=lambda _state: None),
        on_step=steps.append,
        handover=fetch_agent.Handover(
            decide=lambda _state, _candidates: fetch_agent.DOWNLOAD
        ),
    )

    assert steps[-1].from_model is True


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ("download", fetch_agent.DOWNLOAD),
        ("Download", fetch_agent.DOWNLOAD),
        ("fallback_resolve：直链过期了", fetch_agent.FALLBACK_RESOLVE),
        ("none", None),
        ("downloads", None),
        ("", None),
    ],
)
def test_the_model_reply_is_read_leniently(reply: str, expected: str | None) -> None:
    candidates = [fetch_agent.DOWNLOAD, fetch_agent.FALLBACK_RESOLVE]

    assert fetch_agent._pick_action(reply, candidates) == expected


def test_decision_prompt_states_the_facts_and_the_toolbox() -> None:
    state = _stuck_state(has_fallback_key=True)
    state.platform = "kuaishou"

    _system, user = fetch_agent.decision_prompt(
        state, [fetch_agent.DOWNLOAD, fetch_agent.FALLBACK_RESOLVE]
    )

    assert "kuaishou" in user
    assert "下载音轨" in user and "兜底解析" in user
    assert "主链路试过 2 次" in user
    assert "只回一个动作名" in user


# —— 工具箱接到流水线上 ——


def _stub_transcribe(monkeypatch, text: str = "文案" * 30, seconds: float = 9.0) -> None:
    stub_engine(monkeypatch, "sensevoice-small")
    monkeypatch.setattr(
        worker_module.transcriber,
        "transcribe",
        lambda _path, callback: ([TranscriptChunk(0, int(seconds * 1000), text)], seconds),
    )


def _mark_usage_settled(job_id: str) -> None:
    """把这次任务标记成「用量已结算」。

    测试共用一个本地库，未结算的完成任务会被 test_quota_gate 的「补报用量」用例
    一起算进去，所以自己造的账自己销掉。
    """

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        if job is not None:
            job.usage_reported_at = utcnow()
            session.commit()


def test_worker_retries_the_download_before_falling_back(monkeypatch, tmp_path) -> None:
    """第一次下载被拦、第二次成功：任务照样完成，不必绕远路走兜底。"""

    init_database()
    audio = tmp_path / "source.mp4"
    wav = tmp_path / "audio.wav"
    audio.write_bytes(b"video")
    wav.write_bytes(b"wav")
    attempts = {"download": 0}

    monkeypatch.setattr(worker_module, "read_fallback_api_key", lambda _session: "sk-test")
    monkeypatch.setattr(
        worker_module,
        "resolve_video",
        lambda *_args, **_kwargs: MediaInfo(
            title="快手视频", platform="kuaishou", duration_seconds=9
        ),
    )

    def flaky(*_args, **_kwargs):
        attempts["download"] += 1
        if attempts["download"] == 1:
            raise PlatformError("下载快手视频失败，请稍后重试")
        return audio

    monkeypatch.setattr(worker_module, "download_audio_source", flaky)
    monkeypatch.setattr(
        worker_module.fallback_api,
        "resolve",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("重试成功后不该再走兜底")
        ),
    )
    monkeypatch.setattr(worker_module, "convert_to_wav", lambda _source, _target: wav)
    _stub_transcribe(monkeypatch)

    with SessionLocal() as session:
        job = create_job(
            session,
            JobCreate(source_type="url", source="https://v.kuaishou.com/example", mode="fast"),
        )
        job_id = job.id

    LocalWorker()._process(job_id)

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status == "completed"

    assert attempts["download"] == 2
    _mark_usage_settled(job_id)


def test_worker_resolves_a_fresh_fallback_link_when_download_fails(monkeypatch, tmp_path) -> None:
    """兜底直链过期时重新解析一条新的，而不是直接放弃这次任务。"""

    init_database()
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    calls = {"resolve": 0, "download": 0}

    monkeypatch.setattr(worker_module, "read_fallback_api_key", lambda _session: "sk-test")
    monkeypatch.setattr(
        worker_module,
        "resolve_video",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            PlatformError("小红书处理失败：触发了风控拦截")
        ),
    )

    def resolve_fallback(*_args, **_kwargs):
        calls["resolve"] += 1
        return _fallback_media()

    def download_fallback(*_args, **_kwargs):
        calls["download"] += 1
        if calls["download"] == 1:
            raise fallback_api.FallbackError("直链已过期")
        return source

    monkeypatch.setattr(worker_module.fallback_api, "resolve", resolve_fallback)
    monkeypatch.setattr(worker_module.fallback_api, "download", download_fallback)
    monkeypatch.setattr(worker_module, "convert_to_wav", lambda _source, _target: source)
    _stub_transcribe(monkeypatch, text="兜底文案" * 20, seconds=4.0)

    with SessionLocal() as session:
        job = create_job(
            session,
            JobCreate(
                source_type="url",
                source="https://www.xiaohongshu.com/explore/6f0000000000000000000001",
                mode="auto",
            ),
        )
        job_id = job.id

    LocalWorker()._process(job_id)

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status == "completed"

    # 第一次直链下载失败 → 重新解析一次拿新直链 → 再下一次
    assert calls == {"resolve": 2, "download": 2}
    _mark_usage_settled(job_id)


def _kuaishou_job(session) -> str:
    job = create_job(
        session,
        JobCreate(source_type="url", source="https://v.kuaishou.com/example", mode="fast"),
    )
    return job.id


def _always(monkeypatch, message: str = "下载快手视频失败，请稍后重试") -> None:
    monkeypatch.setattr(
        worker_module,
        "download_audio_source",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(PlatformError(message)),
    )


def test_worker_lets_the_model_rescue_a_stuck_download(monkeypatch, tmp_path) -> None:
    """规则表没辙（主链路两次、换 UA 一次都没成）时，模型让它再下一次，任务被救回来。"""

    init_database()
    audio = tmp_path / "source.mp4"
    wav = tmp_path / "audio.wav"
    audio.write_bytes(b"video")
    wav.write_bytes(b"wav")
    calls = {"download": 0, "model": 0}

    monkeypatch.setattr(worker_module, "read_fallback_api_key", lambda _session: None)
    monkeypatch.setattr(
        worker_module,
        "resolve_video",
        lambda *_args, **_kwargs: MediaInfo(
            title="快手视频", platform="kuaishou", duration_seconds=9
        ),
    )

    def flaky(*_args, **_kwargs):
        calls["download"] += 1
        if calls["download"] <= 3:
            raise PlatformError("下载快手视频失败，请稍后重试")
        return audio

    def ask_model(_session, _system: str, user: str) -> str:
        calls["model"] += 1
        # 提示词里得带上「能挑哪些招」和「已经试过什么」
        assert "下载音轨" in user
        return "download"

    monkeypatch.setattr(worker_module, "download_audio_source", flaky)
    monkeypatch.setattr(worker_module, "_ask_summary_model", ask_model)
    monkeypatch.setattr(worker_module, "convert_to_wav", lambda _source, _target: wav)
    _stub_transcribe(monkeypatch)

    with SessionLocal() as session:
        job_id = _kuaishou_job(session)

    LocalWorker()._process(job_id)

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status == "completed"

    # 主链路两次 + 换一版 UA 一次 + 模型建议的再一次
    assert calls == {"download": 4, "model": 1}
    _mark_usage_settled(job_id)


def test_worker_keeps_the_original_error_when_the_model_cannot_help(monkeypatch) -> None:
    """模型这条路不通时，任务报的还是原来那条错，不会变成内部错误。"""

    init_database()
    monkeypatch.setattr(worker_module, "read_fallback_api_key", lambda _session: None)
    monkeypatch.setattr(
        worker_module,
        "resolve_video",
        lambda *_args, **_kwargs: MediaInfo(
            title="快手视频", platform="kuaishou", duration_seconds=9
        ),
    )
    _always(monkeypatch)

    def ask_model(*_args, **_kwargs):
        raise RuntimeError("模型服务不通")

    monkeypatch.setattr(worker_module, "_ask_summary_model", ask_model)

    with SessionLocal() as session:
        job_id = _kuaishou_job(session)

    LocalWorker()._process(job_id)

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status == "failed"
        assert job.error_code == "PLATFORM_ERROR"
        assert job.error_message == "下载快手视频失败，请稍后重试"


def test_worker_skips_the_model_when_the_handover_switch_is_off(monkeypatch) -> None:
    init_database()
    monkeypatch.setattr(worker_module.settings, "agent_handover", False)
    monkeypatch.setattr(worker_module, "read_fallback_api_key", lambda _session: None)
    monkeypatch.setattr(
        worker_module,
        "resolve_video",
        lambda *_args, **_kwargs: MediaInfo(
            title="快手视频", platform="kuaishou", duration_seconds=9
        ),
    )
    _always(monkeypatch)
    monkeypatch.setattr(
        worker_module,
        "_ask_summary_model",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("关掉开关后一次模型都不该调")
        ),
    )

    with SessionLocal() as session:
        job_id = _kuaishou_job(session)

    LocalWorker()._process(job_id)

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status == "failed"
        assert job.error_message == "下载快手视频失败，请稍后重试"


def test_worker_can_be_told_not_to_open_a_browser_by_itself(monkeypatch) -> None:
    """关掉自动取凭据后：不许有窗口自己弹出来，缺凭据就直接给「去哪儿配」的提示。"""

    init_database()
    monkeypatch.setattr(worker_module.settings, "agent_auto_credentials", False)
    monkeypatch.setattr(worker_module, "read_fallback_api_key", lambda _session: None)
    monkeypatch.setattr(
        worker_module,
        "materialize_cookie_file",
        lambda _platform: (_ for _ in ()).throw(CredentialError("抖音需要访问凭据才能解析")),
    )
    monkeypatch.setattr(
        worker_module,
        "acquire_guest_credentials",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("关掉开关后不该开浏览器")
        ),
    )

    with SessionLocal() as session:
        job = create_job(
            session,
            JobCreate(source_type="url", source="https://v.douyin.com/XBwlKFr1ya0/", mode="auto"),
        )
        job_id = job.id

    LocalWorker()._process(job_id)

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status == "failed"
        assert job.error_code == "COOKIE_REQUIRED"
        assert job.error_message == "抖音需要访问凭据才能解析"


def test_worker_fetches_missing_credentials_by_itself(monkeypatch, tmp_path) -> None:
    """用户没配抖音凭据时：程序自己开浏览器去取，取到了就用它接着解析。"""

    init_database()
    audio = tmp_path / "source.mp4"
    wav = tmp_path / "audio.wav"
    cookie = tmp_path / "douyin.txt"
    audio.write_bytes(b"video")
    wav.write_bytes(b"wav")
    cookie.write_text("ttwid\t1\n", encoding="utf-8")
    acquired = {"done": False}
    seen: dict[str, object] = {}

    def fake_acquire(platform: str, *, on_progress=None, **_kwargs):
        acquired["done"] = True
        seen["platform"] = platform
        if on_progress is not None:
            on_progress("正在获取访问权限…（已用 8 秒，已读到 3 条）")
        return SimpleNamespace(status="saved", entries=3, message="已获取访问权限")

    monkeypatch.setattr(worker_module, "acquire_guest_credentials", fake_acquire)
    monkeypatch.setattr(
        worker_module,
        "materialize_cookie_file",
        lambda _platform: cookie if acquired["done"] else None,
    )
    monkeypatch.setattr(worker_module, "read_fallback_api_key", lambda _session: None)

    def resolve(url, platform, cookies_file=None, user_agent=None):
        seen["cookies"] = cookies_file
        if cookies_file is None:
            raise CredentialError("抖音需要访问凭据才能解析")
        return MediaInfo(title="抖音视频", platform="douyin", duration_seconds=9)

    monkeypatch.setattr(worker_module, "resolve_video", resolve)
    monkeypatch.setattr(worker_module, "download_audio_source", lambda *_a, **_k: audio)
    monkeypatch.setattr(worker_module, "convert_to_wav", lambda _source, _target: wav)
    _stub_transcribe(monkeypatch)

    with SessionLocal() as session:
        job = create_job(
            session,
            JobCreate(source_type="url", source="https://v.douyin.com/XBwlKFr1ya0/", mode="auto"),
        )
        job_id = job.id

    LocalWorker()._process(job_id)

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status == "completed"

    assert seen["platform"] == "douyin"
    # 解析这一步用的是刚自动取回来的凭据
    assert seen["cookies"] == cookie
    _mark_usage_settled(job_id)


def test_worker_narrates_every_step_to_the_user(monkeypatch, tmp_path) -> None:
    """每一步都要在任务提示里写清楚「第几步、正在做什么」。"""

    init_database()
    audio = tmp_path / "source.mp4"
    wav = tmp_path / "audio.wav"
    audio.write_bytes(b"video")
    wav.write_bytes(b"wav")
    messages: list[str] = []
    real_update = worker_module.update_job

    def spy(session, job, **kwargs):
        message = kwargs.get("message")
        if message:
            messages.append(str(message))
        return real_update(session, job, **kwargs)

    monkeypatch.setattr(worker_module, "update_job", spy)
    monkeypatch.setattr(worker_module, "read_fallback_api_key", lambda _session: None)
    monkeypatch.setattr(
        worker_module,
        "resolve_video",
        lambda *_args, **_kwargs: MediaInfo(
            title="快手视频", platform="kuaishou", duration_seconds=9
        ),
    )
    monkeypatch.setattr(worker_module, "download_audio_source", lambda *_args, **_kwargs: audio)
    monkeypatch.setattr(worker_module, "convert_to_wav", lambda _source, _target: wav)
    _stub_transcribe(monkeypatch)

    with SessionLocal() as session:
        job_id = _kuaishou_job(session)

    LocalWorker()._process(job_id)

    assert any(item.startswith("第 1 步 · 读取平台凭据") for item in messages)
    assert any(item.startswith("第 2 步 · 本机解析") for item in messages)
    assert any(item.startswith("第 3 步 · 下载音轨") for item in messages)
    assert any("音轨已下载完成" in item for item in messages)
    _mark_usage_settled(job_id)


def test_worker_reads_a_blocked_note_with_the_local_browser(monkeypatch, tmp_path) -> None:
    """HTTP 解析被风控拦下时，用本机浏览器打开作品页把笔记读回来。"""

    init_database()
    audio = tmp_path / "source.mp4"
    wav = tmp_path / "audio.wav"
    audio.write_bytes(b"video")
    wav.write_bytes(b"wav")
    opened: list[str] = []
    note = {
        "noteId": "6f0000000000000000000001",
        "type": "video",
        "title": "浏览器读到的笔记",
        "desc": "正文",
        "user": {"nickName": "作者"},
        "video": {
            "media": {
                "stream": {
                    "h264": [
                        {
                            "masterUrl": "https://cdn.example/v.mp4",
                            "size": 100,
                            "duration": 9000,
                        }
                    ]
                }
            }
        },
    }

    def browse(platform: str, url: str, *_args, **_kwargs) -> dict:
        opened.append(f"{platform}:{url}")
        return note

    monkeypatch.setattr(worker_module, "fetch_note_via_browser", browse)
    monkeypatch.setattr(worker_module, "read_fallback_api_key", lambda _session: None)
    monkeypatch.setattr(
        worker_module,
        "resolve_video",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            PlatformError("小红书处理失败：触发了风控拦截")
        ),
    )
    monkeypatch.setattr(worker_module, "download_audio_source", lambda *_args, **_kwargs: audio)
    monkeypatch.setattr(worker_module, "convert_to_wav", lambda _source, _target: wav)
    _stub_transcribe(monkeypatch)

    with SessionLocal() as session:
        job = create_job(
            session,
            JobCreate(
                source_type="url",
                source="https://www.xiaohongshu.com/explore/6f0000000000000000000001",
                mode="auto",
            ),
        )
        job_id = job.id

    LocalWorker()._process(job_id)

    with SessionLocal() as session:
        job = session.get(Job, job_id)
        assert job is not None
        assert job.status == "completed"
        target = session.get(Document, job.document_id)
        assert target is not None
        assert target.title == "浏览器读到的笔记"

    assert opened == ["xiaohongshu:https://www.xiaohongshu.com/explore/6f0000000000000000000001"]
    _mark_usage_settled(job_id)
