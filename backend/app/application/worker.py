from __future__ import annotations

import json
import logging
import shutil
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, selectinload

from app.application import fetch_agent
from app.application.entitlement import settle_usage
from app.application.fetch_agent import FetchState
from app.application.memory import propose_preference_memory, propose_risk_memory
from app.application.review import keep_repaired, repair_summary, review_summary
from app.application.services import (
    effective_deepseek_api_key,
    effective_summary_base_url,
    effective_summary_model,
    read_fallback_api_key,
    read_settings,
    safe_unlink_upload,
)
from app.application.summarization import (
    MergedSummaryRequest,
    SourceMaterial,
    SummaryRequest,
    SummaryResult,
    generate_merged_summary,
    generate_summary,
    overwrite_summary,
    save_summary,
)
from app.application.summary_agent import run_summary_agent
from app.application.summary_text import markdown_to_html, transcript_with_timecodes
from app.application.token_usage import TokenUsageTracker, TrackingProvider
from app.application.visual_evidence import collect_visual_evidence
from app.config import settings
from app.domain import (
    AccountBlocked,
    EngineUnavailableError,
    JobStage,
    JobStatus,
    MediaInfo,
    ModelEngine,
    TranscriptChunk,
)
from app.domain.summary_options import SummaryOptions, parse_summary_options
from app.infrastructure import (
    account_api,
    fallback_api,
    platform_media,
    transcriber,
    whisper_engine,
)
from app.infrastructure.account_api import AccountApiError
from app.infrastructure.account_store import read_token
from app.infrastructure.bilibili import fetch_platform_subtitles
from app.infrastructure.browser_login import (
    BrowserLoginError,
    acquire_guest_credentials,
    browser_available,
    fetch_note_via_browser,
)
from app.infrastructure.browser_login import (
    supports as browser_supports,
)
from app.infrastructure.cover_store import save_cover
from app.infrastructure.credential_store import (
    COOKIE_DOMAINS,
    CredentialError,
    materialize_cookie_file,
    read_netscape_cookies,
)
from app.infrastructure.credential_store import (
    status as credential_status,
)
from app.infrastructure.database import SessionLocal
from app.infrastructure.deepseek import DeepSeekClient, DeepSeekError, client_from_settings
from app.infrastructure.media import MediaToolError, convert_to_wav, probe_media
from app.infrastructure.model_catalog import require_spec
from app.infrastructure.model_store import ensure_engine_ready, ensure_model_ready
from app.infrastructure.models import (
    Document,
    Job,
    JobBatch,
    SummaryDocument,
    TranscriptSegment,
    utcnow,
)
from app.infrastructure.platform_media import (
    ALT_MOBILE_UA,
    PlatformError,
    download_audio_source,
    fetch_subtitles,
    platform_label,
    resolve_video,
)
from app.infrastructure.text_variant import simplify_chunks
from app.infrastructure.transcriber import ModelNotFoundError, NoSpeechError

logger = logging.getLogger(__name__)


def build_summary_client(session: Session | None = None):
    """总结用的模型客户端。测试里替换掉它，整条流水线就能不花钱地跑通。"""

    if session is None:
        # 没有库就没有用户设置，按环境变量办
        return client_from_settings("")
    return client_from_settings(
        effective_deepseek_api_key(session),
        base_url=effective_summary_base_url(session),
        model=effective_summary_model(session),
    )


_GATE_CHECKED_AT: dict[str, float] = {}
_GATE_INTERVAL_SECONDS = 10.0


def ensure_account_active(key: str, *, force: bool = False) -> None:
    """运行中的任务也要重新确认账号状态；每 10 秒最多查一次 Supabase。"""

    if not settings.account_gate_enabled:
        return
    now = time.monotonic()
    last = _GATE_CHECKED_AT.get(key, 0.0)
    if not force and now - last < _GATE_INTERVAL_SECONDS:
        return
    _GATE_CHECKED_AT[key] = now
    token = read_token()
    if not token:
        raise AccountBlocked("登录已失效，请重新登录")
    try:
        status = account_api.quota_check(token, 0)
    except AccountApiError as exc:
        raise AccountBlocked(f"无法确认账号状态：{exc}") from exc
    if not status.get("allowed"):
        raise AccountBlocked(str(status.get("reason") or "账号已被停用"))


class AccountGateProvider:
    """在每次模型调用前检查账号；被停用后不再继续调用大模型。"""

    def __init__(self, inner, key: str) -> None:
        self._inner = inner
        self._key = key

    def complete(
        self, system: str, user: str, *, max_tokens: int, temperature: float = 0.3
    ):
        ensure_account_active(self._key)
        return self._inner.complete(
            system,
            user,
            max_tokens=max_tokens,
            temperature=temperature,
        )

    def complete_once(
        self, system: str, user: str, *, max_tokens: int, temperature: float = 0.3
    ):
        ensure_account_active(self._key)
        return self._inner.complete_once(
            system,
            user,
            max_tokens=max_tokens,
            temperature=temperature,
        )


def build_tracked_summary_client(
    session: Session,
    usage: TokenUsageTracker,
    *,
    guard_key: str | None = None,
):
    """给总结链路套一层用量累计；所有模型调用共用同一个 tracker。"""

    provider = TrackingProvider(build_summary_client(session), usage)
    if guard_key and settings.account_gate_enabled:
        return AccountGateProvider(provider, guard_key)
    return provider


def record_timing(session: Session, job: Job, key: str, seconds: float) -> None:
    """把某一阶段的实测耗时写进任务，供下一次预估自我校准。"""

    try:
        timings = json.loads(job.stage_timings or "{}")
    except ValueError:
        timings = {}
    timings[key] = round(max(0.0, seconds), 2)
    job.stage_timings = json.dumps(timings, ensure_ascii=False)
    session.commit()

ACCURATE_MODE = "accurate"
FAST_MODE_LABEL = "极速文本"
ACCURATE_MODE_LABEL = "精准时间轴"

# 已接入的链接平台。除 B站外都没有可读取的平台字幕，解析后直接走音轨识别。
SUPPORTED_PLATFORMS = {"bilibili", "douyin", "kuaishou", "xiaohongshu", "wechat"}
PLATFORM_SUBTITLE_PLATFORMS = {"bilibili"}
# 本机没有解析方案的平台，只能走兜底解析接口：视频号（网关的 /api/wxsph）。
# 这条依赖是明确的：没配 API Key 时给出可操作提示，而不是伪装成「暂不支持」。
FALLBACK_ONLY_PLATFORMS = {"wechat"}
# 可以「换一版移动端 UA 再试」的平台：抖音那条链路默认是桌面 UA，快手与小红书
# 默认是 iPhone Safari——换个身份都可能绕开按 UA 分组的风控。
UA_PLATFORMS = {"douyin", "kuaishou", "xiaohongshu"}
# 有「用本机浏览器读作品页」解析逻辑的平台：目前只有小红书。
BROWSER_RESOLVE_PLATFORMS = {"xiaohongshu"}


def credential_required(platform: str) -> bool:
    """这个平台是不是必须配凭据才能解析（抖音是，B站与小红书不是）。"""

    try:
        return credential_status(platform).required
    except CredentialError:
        # 不在凭据体系里的平台（快手）问不出状态，按「不需要」处理
        return False


def can_acquire_credentials(platform: str) -> bool:
    """能不能自己动手去取这个平台的游客凭据：有入口页，且本机装了 Chrome/Edge。"""

    if not settings.agent_auto_credentials:
        return False
    return browser_supports(platform) and browser_available()


class JobCancelled(RuntimeError):
    pass


class UnsupportedSource(RuntimeError):
    pass


def format_clock(milliseconds: int) -> str:
    total_seconds = max(0, milliseconds) // 1000
    return f"{total_seconds // 60:02d}:{total_seconds % 60:02d}"


def audio_stage_message(job: Job, label: str) -> str:
    """下载音轨前的提示；区分「主动跳过字幕」和「平台本来就没有字幕」。"""

    if not job.prefer_subtitle:
        return "已跳过平台字幕，正在下载音轨"
    if job.platform in PLATFORM_SUBTITLE_PLATFORMS:
        return "没有可用字幕，正在下载音轨"
    return f"{label}没有可读取的字幕，正在下载音轨"


def update_job(
    session: Session,
    job: Job,
    *,
    stage: JobStage | None = None,
    progress: int | None = None,
    message: str | None = None,
) -> None:
    if stage is not None:
        job.stage = stage.value
    if progress is not None:
        job.progress = max(0, min(progress, 100))
    if message is not None:
        job.message = message
    session.commit()


def ensure_active(session: Session, job: Job) -> None:
    session.refresh(job)
    if job.status == JobStatus.CANCELLED.value:
        raise JobCancelled("任务已取消")


def create_document(session: Session, job: Job, info: MediaInfo) -> Document:
    document = Document(
        title=info.title,
        platform=info.platform,
        source_type=job.source_type,
        source_value=job.source_value,
        # 文案库里要能看出这条是单条提取还是批量提取来的
        source_kind="batch" if job.batch_id else "single",
        status="processing",
        duration_seconds=info.duration_seconds,
        uploader=info.uploader,
        description=info.description,
    )
    session.add(document)
    session.flush()
    # 封面是带时效的远程地址，立刻另存到本机；失败也不影响提取
    document.cover_file = save_cover(document.id, info.thumbnail)
    job.document_id = document.id
    session.commit()
    return document


def save_transcript(
    session: Session,
    document: Document,
    chunks: list[TranscriptChunk],
    duration: float | None,
) -> None:
    # 落库前统一字形：faster-whisper 的中文输出常是繁体，识别原文也一并转，
    # 避免正文与原文两种字形对不上。
    chunks = simplify_chunks(chunks)
    document.segments.clear()
    document.segments.extend(
        TranscriptSegment(
            position=index,
            start_ms=chunk.start_ms,
            end_ms=chunk.end_ms,
            raw_text=chunk.text,
            text=chunk.text,
        )
        for index, chunk in enumerate(chunks)
    )
    document.duration_seconds = duration or document.duration_seconds
    document.word_count = sum(len(chunk.text.strip()) for chunk in chunks)
    document.status = "draft"
    session.commit()


def _credential_summary(platform: str, cookie_file: Path | None) -> str:
    """把本次任务实际带上的凭据写进日志，便于区分「没送到」和「被平台拒绝」。"""

    if cookie_file is None:
        return "未携带访问凭据"
    domain = COOKIE_DOMAINS.get(platform)
    if not domain:
        return "该平台不读取凭据"
    pairs = read_netscape_cookies(cookie_file, domain)
    names = "、".join(sorted(pairs)[:10]) or "无匹配条目"
    return f"携带 {len(pairs)} 条凭据（{names}）"


def error_details(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, AccountBlocked):
        return "ACCOUNT_DISABLED", str(exc)
    if isinstance(exc, DeepSeekError):
        # 总结失败的原因要原样透出（Key 无效 / 余额不足 / 限流），前端据此引导用户
        return exc.code, str(exc)
    if isinstance(exc, ModelNotFoundError):
        return "MODEL_NOT_FOUND", str(exc)
    if isinstance(exc, EngineUnavailableError):
        return "ENGINE_UNAVAILABLE", str(exc)
    if isinstance(exc, MediaToolError):
        return "MEDIA_TOOL_ERROR", str(exc)
    if isinstance(exc, CredentialError):
        return "COOKIE_REQUIRED", str(exc)
    if isinstance(exc, PlatformError):
        return exc.code, str(exc)
    if isinstance(exc, (NoSpeechError, whisper_engine.WhisperNoSpeechError)):
        return "NO_SPEECH", str(exc)
    if isinstance(exc, UnsupportedSource):
        return "UNSUPPORTED_SOURCE", str(exc)
    return "PROCESSING_ERROR", str(exc) or "处理失败"


# 决策调用是尽力而为：超时短、只试一次，拿不到主意就按原来的方式收场
HANDOVER_TIMEOUT_SECONDS = 12.0


def _ask_summary_model(session: Session, system: str, user: str) -> str:
    """把决策提示词交给用户配置的那家模型（就是总结用的那家）。"""

    client = DeepSeekClient(
        effective_deepseek_api_key(session),
        base_url=effective_summary_base_url(session),
        model=effective_summary_model(session),
        timeout=HANDOVER_TIMEOUT_SECONDS,
    )
    return client.complete_once(system, user, max_tokens=16, temperature=0.0).text


def build_handover(session: Session) -> fetch_agent.Handover | None:
    """规则表没辙时请模型接手挑下一步（见 fetch_agent.run 的 handover）。

    返回 None 表示不接管：开关关着、或者还没配总结用的 Key，都走这里——获取链路
    完全按规则表走，一次模型都不会调。决策的输入只有元信息（平台、错误、试过哪些
    路、还剩哪些招），不含音视频与文案，所以这一步比总结轻得多。
    """

    if not settings.agent_handover:
        return None
    if not effective_deepseek_api_key(session).strip():
        return None

    def decide(state: FetchState, candidates: list[str]) -> str | None:
        # 只在已经拿到作品信息之后才接管：成品要的是标题、时长这些来源信息，
        # 光有音轨还成不了一篇文案（要放开这条限制，得先给成品一个兜底标题）。
        if state.info is None:
            return None
        system, user = fetch_agent.decision_prompt(state, candidates)
        return _ask_summary_model(session, system, user)

    return fetch_agent.Handover(decide=decide)


class _FetchTools:
    """获取阶段的工具箱：一个动作只做一件事，并把结果写回 state。

    动作之间不互相调用，谁先谁后由 fetch_agent 的策略表决定。失败在这里不往外抛
    （原因记进 state，由策略决定还有没有下一招），只有策略走完还没结果时，才由
    fetch_agent.finish 归纳成一条错误抛给上层。

    这些工具刻意留在 worker 模块里：现有测试都是往 worker 的模块属性上打桩的
    （resolve_video、download_audio_source 这些），桩位不动，测试才继续有效。

    每一步通过 begin()/say() 把「正在进行什么环节」写进任务，用户在界面上能看见
    程序在做什么、为什么换招。
    """

    def __init__(self, session: Session, job: Job, workspace: Path, state: FetchState) -> None:
        self.session = session
        self.job = job
        self.workspace = workspace
        self.state = state
        self.cookie_file: Path | None = None
        self.document: Document | None = None
        self.step: fetch_agent.Step | None = None

    def table(self) -> dict[str, Callable[[FetchState], None]]:
        """动作名到实现的对照表，交给 fetch_agent 配成工具箱（见 toolbox_for）。"""

        return {
            fetch_agent.CREDENTIAL: self.read_credential,
            fetch_agent.CREDENTIAL_ACQUIRE: self.acquire_credential,
            fetch_agent.RESOLVE: self.resolve,
            fetch_agent.RESOLVE_ALT_UA: self.resolve_alt_ua,
            fetch_agent.BROWSER_RESOLVE: self.browser_resolve,
            fetch_agent.FALLBACK_RESOLVE: self.fallback_resolve,
            fetch_agent.FALLBACK_ALT: self.fallback_alt,
            fetch_agent.SUBTITLE_API: self.subtitle_api,
            fetch_agent.SUBTITLE_YTDLP: self.subtitle_ytdlp,
            fetch_agent.DOWNLOAD: self.download,
            fetch_agent.DOWNLOAD_ALT_UA: self.download_alt_ua,
            fetch_agent.FALLBACK_DOWNLOAD: self.fallback_download,
        }

    # —— 每一步都告诉用户现在在做什么 ——
    def begin(self, step: fetch_agent.Step) -> None:
        self.step = step
        self.say("")

    def say(self, text: str) -> None:
        """把当前这一步的进展写进任务提示。"""

        step = self.step
        action = step.action if step is not None else ""
        label = step.label if step is not None else "获取"
        index = step.index if step is not None else 0
        note = "（模型建议）" if step is not None and step.from_model else ""
        head = f"第 {index} 步 · {label}{note}"
        update_job(
            self.session,
            self.job,
            stage=fetch_agent.ACTION_STAGES.get(action) or JobStage.RESOLVING,
            progress=max(
                self.job.progress or 0, fetch_agent.ACTION_PROGRESS.get(action, 0)
            ),
            message=f"{head}：{text}" if text else f"{head}…",
        )

    # —— 本机的招数 ——
    def read_credential(self, state: FetchState) -> None:
        """把平台的访问凭据解密到临时文件，供下载器与平台接口读取。"""

        state.credential_tried = True
        self.say("正在读取本机保存的访问凭据")
        try:
            self.cookie_file = materialize_cookie_file(self.job.platform)
        except CredentialError as exc:
            # 凭据读不出来（多是换了 Windows 账号或文件损坏）：不打断流程，
            # 配了兜底 Key 的话后面还有一条路可走
            state.credential_error = exc
            logger.warning("任务 %s 凭据不可用：%s", self.job.id, exc)
            self.say(f"本机凭据读不出来：{exc}")
            return
        state.cookie_ready = self.cookie_file is not None
        self.say("本机已有访问凭据" if state.cookie_ready else "本机还没有这个平台的访问凭据")

    def acquire_credential(self, state: FetchState) -> None:
        """自己动手去取游客访问凭据：开一次本机浏览器，用户不需要点任何东西。"""

        state.credential_acquire_tried = True
        self.say("正在打开浏览器自动获取访问权限，你不需要任何操作（最长等 3 分钟）")
        try:
            session = acquire_guest_credentials(
                self.job.platform, on_progress=lambda text: self.say(text)
            )
        except (BrowserLoginError, CredentialError) as exc:
            state.credential_acquire_error = exc
            logger.warning("任务 %s 自动获取访问权限没成：%s", self.job.id, exc)
            self.say(f"自动获取没成功：{exc}")
            return
        state.credential_acquire_error = None
        state.credential_acquired = True
        try:
            self.cookie_file = materialize_cookie_file(self.job.platform)
        except CredentialError as exc:
            state.credential_acquire_error = exc
            self.say(f"凭据已经存下来了，但读的时候出了问题：{exc}")
            return
        # 之前「凭据读不出来」的记帐作废：现在手里有新的了
        state.credential_error = None
        state.cookie_ready = self.cookie_file is not None
        self.say(f"已自动拿到访问权限（{session.entries} 条凭据），继续解析")

    def resolve(self, state: FetchState) -> None:
        """本机解析作品链接；失败的原因留下来，由策略决定下一步。"""

        state.resolve_attempts += 1
        self.say("正在读取作品信息")
        try:
            info = resolve_video(self.job.source_value, self.job.platform, self.cookie_file)
        except (PlatformError, CredentialError) as exc:
            state.resolve_error = exc
            # 排查用：平台报「需要凭据」时，日志里要能看出这次到底带了什么，
            # 否则「已配置凭据但被拒」和「凭据没送到」两种情况长得一模一样
            logger.warning(
                "任务 %s 解析失败（%s）：%s（%s）",
                self.job.id,
                self.job.platform,
                exc,
                _credential_summary(self.job.platform, self.cookie_file),
            )
            self.say(f"解析没成功：{exc}")
            return
        state.resolve_error = None
        self._attach(info)

    def resolve_alt_ua(self, state: FetchState) -> None:
        """换一版移动端 UA 再解析：平台风控常按 UA 分组。"""

        state.resolve_alt_ua_tried = True
        state.resolve_attempts += 1
        self.say("换一版移动端 UA 重新解析")
        try:
            info = resolve_video(
                self.job.source_value,
                self.job.platform,
                self.cookie_file,
                ALT_MOBILE_UA,
            )
        except (PlatformError, CredentialError) as exc:
            state.resolve_error = exc
            logger.info("任务 %s 换 UA 解析没成：%s", self.job.id, exc)
            self.say(f"换 UA 也没解析出来：{exc}")
            return
        state.resolve_error = None
        self._attach(info)

    def browser_resolve(self, state: FetchState) -> None:
        """用本机浏览器打开作品页直接读数据（真实指纹，风控基本不拦）。"""

        state.browser_resolve_tried = True
        self.say("正在打开本机浏览器读取作品页，读到的窗口会自动关掉")
        try:
            if self.job.platform != "xiaohongshu":
                raise BrowserLoginError(
                    f"{platform_label(self.job.platform)}还没有「用浏览器读作品页」的解析逻辑"
                )
            note = fetch_note_via_browser("xiaohongshu", self.job.source_value)
            info = platform_media.remember_xiaohongshu_note(self.job.source_value, note)
        except (BrowserLoginError, PlatformError, CredentialError) as exc:
            state.resolve_error = state.resolve_error or PlatformError(str(exc))
            logger.info("任务 %s 浏览器读作品页没成：%s", self.job.id, exc)
            self.say(f"浏览器读作品页没成功：{exc}")
            return
        state.resolve_error = None
        self._attach(info)

    def _attach(self, info: MediaInfo) -> None:
        """来源信息一到手就登记文档：封面是带时效的远程地址，得趁热另存。"""

        self.state.info = info
        if self.document is None:
            self.document = create_document(self.session, self.job, info)

    # —— 兜底的招数 ——
    def fallback_resolve(self, state: FetchState) -> None:
        """改用第三方兜底接口解析：拿标题、作者、封面和一串带签名的直链。"""

        state.fallback_resolve_count += 1
        api_key = read_fallback_api_key(self.session)
        if not api_key:
            # 策略表本不该在没有 Key 时点这个名，留一手免得静默出错
            state.fallback_error = fallback_api.FallbackError("没有配置兜底解析的 API Key")
            return
        reason = (
            f"{platform_label(self.job.platform)}由兜底解析接口处理"
            if self.job.platform in FALLBACK_ONLY_PLATFORMS
            else "主链路解析失败"
        )
        try:
            media = fallback_api.resolve(self.job.source_value, api_key, self.job.platform)
        except fallback_api.FallbackError as exc:
            state.fallback_error = exc
            self.say(f"兜底解析也没成功：{exc}")
            return
        logger.info("任务 %s 兜底接口解析成功：%s", self.job.id, media.title)
        state.fallback_error = None
        state.fallback_media = media
        state.fallback_download_attempts = 0  # 换了一张新直链，重新计数
        self._attach(media.to_media_info(self.job.platform))
        self.say(f"{reason}，拿到「{media.title}」的直链")

    def fallback_alt(self, state: FetchState) -> None:
        """让兜底网关换一个端点重新解析（顺带拿到一条新直链）。"""

        state.fallback_alt_tried = True
        state.fallback_resolve_count += 1
        api_key = read_fallback_api_key(self.session)
        if not api_key:
            state.fallback_error = fallback_api.FallbackError("没有配置兜底解析的 API Key")
            return
        self.say("正在让兜底网关换一个端点重新解析")
        try:
            media = fallback_api.resolve(
                self.job.source_value,
                api_key,
                self.job.platform,
                paths=(fallback_api.AGGREGATE_PATH,),
            )
        except fallback_api.FallbackError as exc:
            state.fallback_error = exc
            self.say(f"换端点也没成功：{exc}")
            return
        state.fallback_error = None
        state.fallback_download_attempts = 0  # 新直链，重新计数
        self._attach(media.to_media_info(self.job.platform))
        self.say(f"换端点拿到了新的直链（{media.title}）")

    # —— 字幕：能读到字幕就不必下音轨 ——
    def subtitle_api(self, state: FetchState) -> None:
        """平台自己的字幕接口（免登录也能拿到 B站的 AI 字幕）。"""

        state.subtitle_attempts += 1
        self.say("正在读取平台字幕")
        chunks = fetch_platform_subtitles(self.job.source_value, self.cookie_file)
        ensure_active(self.session, self.job)
        if chunks:
            state.chunks = list(chunks)
            self.say(f"拿到 {len(chunks)} 段平台字幕，不必下载音轨了")
        else:
            self.say("这个平台没有可读的字幕")

    def subtitle_ytdlp(self, state: FetchState) -> None:
        """平台接口没拿到字幕时，让下载器再试一次。"""

        state.subtitle_attempts += 1
        self.say("让下载器再找一次字幕")
        try:
            chunks = fetch_subtitles(
                self.job.source_value, self.workspace, self.job.platform, self.cookie_file
            )
        except PlatformError as exc:
            # 字幕只是省时间的一条捷径，这条支路失败不该拖垮整条链路：
            # 记一笔，接着去下音轨识别
            logger.warning("任务 %s 读取下载器字幕失败：%s", self.job.id, exc)
            self.say(f"下载器也没找到字幕：{exc}")
            return
        ensure_active(self.session, self.job)
        if chunks:
            state.chunks = list(chunks)
            self.say(f"拿到 {len(chunks)} 段字幕，不必下载音轨了")
        else:
            self.say("没有字幕可用，准备下载音轨")

    # —— 音轨 ——
    def download(self, state: FetchState) -> None:
        """下载音轨（主链路）。风控是概率性的，所以策略允许再给一次机会。"""

        state.download_attempts += 1
        self.say(
            audio_stage_message(self.job, platform_label(self.job.platform))
            if state.download_attempts == 1
            else "上一次没下载下来，正在重试"
        )
        started = time.monotonic()
        try:
            media = download_audio_source(
                self.job.source_value, self.workspace, self.job.platform, self.cookie_file
            )
        except PlatformError as exc:
            state.download_error = exc
            logger.warning(
                "任务 %s 下载失败（第 %d 次）：%s", self.job.id, state.download_attempts, exc
            )
            self.say(f"下载没成功：{exc}")
        else:
            state.media = media
            state.download_error = None
            self.say("音轨已下载完成")
        finally:
            state.download_seconds += max(0.0, time.monotonic() - started)

    def download_alt_ua(self, state: FetchState) -> None:
        """换一版移动端 UA 再下载一次。"""

        state.download_alt_ua_tried = True
        state.download_attempts += 1
        self.say("换一版移动端 UA 重新下载")
        started = time.monotonic()
        try:
            media = download_audio_source(
                self.job.source_value,
                self.workspace,
                self.job.platform,
                self.cookie_file,
                ALT_MOBILE_UA,
            )
        except PlatformError as exc:
            state.download_error = exc
            logger.info("任务 %s 换 UA 下载没成：%s", self.job.id, exc)
            self.say(f"换 UA 也没下载下来：{exc}")
        else:
            state.media = media
            state.download_error = None
            self.say("换 UA 之后下载成功")
        finally:
            state.download_seconds += max(0.0, time.monotonic() - started)

    def fallback_download(self, state: FetchState) -> None:
        """用兜底接口给的直链下载；直链带时效签名，只能现取现用。"""

        media = state.fallback_media
        if media is None:
            return
        state.fallback_download_attempts += 1
        self.say("正在用兜底直链下载")
        started = time.monotonic()
        try:
            path = fallback_api.download(media, self.workspace)
        except fallback_api.FallbackError as exc:
            # 用 PlatformError 包一层：与平台下载失败共用同一个错误码
            state.fallback_download_error = PlatformError(str(exc))
            self.say(f"兜底直链没下载下来：{exc}")
        else:
            state.media = path
            state.fallback_download_error = None
            self.say("兜底直链下载完成")
        finally:
            state.download_seconds += max(0.0, time.monotonic() - started)


class LocalWorker:
    # 低于这个字数的文案不调模型：既省一次调用，也避免生成一堆空话
    MIN_SUMMARY_CHARS = 50

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        with SessionLocal() as session:
            session.execute(
                update(Job)
                .where(Job.status == JobStatus.RUNNING.value)
                .values(
                    status=JobStatus.QUEUED.value,
                    stage=JobStage.WAITING.value,
                    message="应用重启，任务已恢复等待",
                )
            )
            session.commit()
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="local-transcript-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)

    def _claim_next(self) -> str | None:
        with SessionLocal() as session:
            job = session.scalar(
                select(Job)
                .outerjoin(JobBatch, Job.batch_id == JobBatch.id)
                .where(
                    Job.status == JobStatus.QUEUED.value,
                    or_(Job.batch_id.is_(None), JobBatch.control_status == "active"),
                )
                .order_by(Job.created_at.asc(), Job.batch_position.asc())
                .limit(1)
            )
            if not job:
                return None
            # 「只重试总结」的任务已经在总结阶段排队，别把它退回到重新解析
            summary_only = job.stage == JobStage.SUMMARIZING.value
            job.status = JobStatus.RUNNING.value
            job.stage = JobStage.SUMMARIZING.value if summary_only else JobStage.RESOLVING.value
            job.progress = 88 if summary_only else 3
            job.message = "正在准备生成总结文档" if summary_only else "正在读取来源信息"
            session.commit()
            return job.id

    def _run(self) -> None:
        while not self._stop.is_set():
            job_id = self._claim_next()
            if not job_id:
                # 队列空的时候顺手看看有没有「视频都提取完了、只差合并」的批次。
                # 应用中途重启也能靠这里接上，不用用户再点一次重试。
                self._resume_batch_summaries()
                self._stop.wait(0.6)
                continue
            self._process(job_id)
            self._resume_batch_summaries()

    def _process(self, job_id: str) -> None:
        workspace = settings.work_dir / job_id
        workspace.mkdir(parents=True, exist_ok=True)
        try:
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                if not job:
                    return
                ensure_account_active(job.id, force=True)
                # 文案已经在库里：这是「只重试总结」或「换选项重新生成」，跳过提取与识别
                ready = session.get(Document, job.document_id) if job.document_id else None
                if ready is not None and ready.segments:
                    self._summarize(session, job, ready)
                    self._complete_job(session, job, workspace)
                    return

                extract_started = time.monotonic()
                chunks, info = self._extract(session, job, workspace)
                record_timing(session, job, "extract", time.monotonic() - extract_started)
                ensure_active(session, job)

                document = session.get(Document, job.document_id) if job.document_id else None
                if not document:
                    document = create_document(session, job, info)
                save_transcript(session, document, chunks, info.duration_seconds)

                # 本地视频才有完整画面；链接下载的是音轨。画面分析失败不阻塞提取，
                # Agent 会自动退回纯文本证据。
                if job.summary_agent_mode == "smart" and job.source_type == "file":
                    try:
                        update_job(
                            session,
                            job,
                            stage=JobStage.WRITING,
                            progress=91,
                            message="正在识别视频画面里的文字，帮助总结更完整",
                        )
                        visual = collect_visual_evidence(
                            session,
                            document,
                            Path(job.source_value),
                            workspace,
                        )
                        logger.info("任务 %s 画面证据：%s", job.id, visual.note)
                    except Exception as exc:  # noqa: BLE001 - 画面只是增强
                        logger.warning("任务 %s 画面分析降级：%s", job.id, exc)

                self._summarize(session, job, document)
                self._complete_job(session, job, workspace)
        except JobCancelled:
            logger.info("Job %s cancelled", job_id)
            self._cleanup_incomplete(job_id, workspace)
        except Exception as exc:
            logger.exception("Job %s failed", job_id)
            code, message = error_details(exc)
            with SessionLocal() as session:
                job = session.get(Job, job_id)
                if job and job.status != JobStatus.CANCELLED.value:
                    job.status = JobStatus.FAILED.value
                    job.message = message
                    job.error_code = code
                    job.error_message = message
                    session.commit()
            self._cleanup_incomplete(job_id, workspace)

    def _cleanup_incomplete(self, job_id: str, workspace: Path) -> None:
        with SessionLocal() as session:
            job = session.get(Job, job_id)
            if not job:
                return
            document = session.get(Document, job.document_id) if job.document_id else None
            if document and not document.segments:
                job.document_id = None
                session.delete(document)
                session.commit()
            if job.source_type == "file":
                safe_unlink_upload(job.source_value)
        shutil.rmtree(workspace, ignore_errors=True)

    def _complete_job(self, session: Session, job: Job, workspace: Path) -> None:
        """收尾：写完成状态、按设置清理临时文件。提取与「只重试总结」两条路都走它。"""

        job.status = JobStatus.COMPLETED.value
        job.stage = JobStage.DONE.value
        job.progress = 100
        if job.batch is not None and (job.batch.summary_mode or "separate") == "merge":
            job.message = "文案已提取，等待整批合并总结"
        elif job.transcript_source == "subtitle":
            job.message = "平台字幕提取完成，总结文档已生成"
        elif job.model_name:
            job.message = f"已用「{job.model_name}」识别完成，总结文档已生成"
        else:
            job.message = "文案与总结文档已生成"
        # 付费门结算：按这条视频的实际时长记账，只记一次；
        # 报不上（服务端不通）就把标记留着，等下次补报
        if job.usage_reported_at is None:
            document = session.get(Document, job.document_id) if job.document_id else None
            seconds = float(document.duration_seconds or 0.0) if document else 0.0
            if settle_usage(seconds):
                job.usage_reported_at = utcnow()
        session.commit()

        keep_media = bool(read_settings(session)["keep_media"])
        if not keep_media:
            shutil.rmtree(workspace, ignore_errors=True)
            if job.source_type == "file":
                safe_unlink_upload(job.source_value)

    def _summarize(self, session: Session, job: Job, document: Document) -> None:
        """总结阶段：不下载、不识别，只把已落库的文案送给模型。"""

        options = parse_summary_options(json.loads(job.summary_options or "{}"))
        batch = job.batch
        # 整批合并：这条子任务只负责提取。稿子要等全批到齐、按视频顺序一起写，
        # 由 _run_batch_summary 接着做；这里提前出稿反而会多花钱又多出几份废稿。
        if batch is not None and (batch.summary_mode or "separate") == "merge":
            job.stage = JobStage.SUMMARIZING.value
            job.progress = 95
            job.message = "文案已提取，等待整批合并总结"
            session.commit()
            return

        job.stage = JobStage.SUMMARIZING.value
        ensure_account_active(job.id, force=True)
        usage = self._job_usage(session, job)

        # 按一组指定素材重新合成（合并稿换选项重新生成走这条）：素材直接来自库，
        # 不再经过提取，也不把旧稿正文当作新稿的依据。
        if job.summary_source_ids:
            documents = self._documents_by_ids(session, job.summary_source_ids)
            if not documents:
                raise DeepSeekError(DeepSeekError.FAILED, "合并稿的素材视频已不存在")
            title = job.summary_title or (
                documents[0].title
                if len(documents) == 1
                else f"{documents[0].title} 等 {len(documents)} 条视频"
            )
            job.progress = 90
            job.message = "正在按这批素材重新合成总结"
            session.commit()
            started = time.monotonic()
            if job.summary_agent_mode == "smart":
                result = run_summary_agent(
                    session,
                    build_tracked_summary_client(session, usage, guard_key=job.id),
                    documents,
                    options,
                    title=title,
                    on_progress=lambda value, _total, message: self._report_job(
                        session, job, value, message
                    ),
                )
            else:
                result = self._generate_merged(
                    session,
                    options,
                    documents,
                    existing_markdown="",
                    title=title,
                    report=lambda value, message: self._report_job(
                        session, job, value, message
                    ),
                    usage=usage,
                    guard_key=job.id,
                )
            if not result.agent_verified:
                result = self._review(
                    session,
                    options,
                    result,
                    title=title,
                    report=lambda value, message: self._report_job(
                        session, job, value, message
                    ),
                    label=f"任务 {job.id}",
                    usage=usage,
                    guard_key=job.id,
                )
            summary = save_summary(
                session,
                document=documents[0],
                job=job,
                options=options,
                result=result,
                model=effective_summary_model(session),
                title=title,
                sources=documents,
            )
            self._remember_summary(session, documents[0], options, result)
            record_timing(session, job, "summarize", time.monotonic() - started)
            job.summary_document_id = summary.id
            job.message = "合并总结文档已生成"
            session.commit()
            return

        job.progress = 90 if job.summary_target_id else 92
        job.message = (
            "正在把这条视频并入已有总结"
            if job.summary_target_id
            else "正在准备生成总结文档"
        )
        session.commit()

        started = time.monotonic()
        if job.summary_target_id:
            summary = self._summarize_into_existing(session, job, document, options)
            record_timing(session, job, "summarize", time.monotonic() - started)
            job.summary_document_id = summary.id
            job.message = (
                "已覆盖原总结稿（覆盖前的版本可在编辑页恢复）"
                if job.summary_output == "overwrite"
                else "合并总结文档已生成"
            )
            session.commit()
            return

        transcript = self._transcript_text(document)
        if len(transcript.strip()) < self.MIN_SUMMARY_CHARS:
            raise DeepSeekError(DeepSeekError.FAILED, "文案太短，无法生成总结")

        def progress(index: int, total: int, message: str) -> None:
            ensure_active(session, job)
            job.progress = min(99, 92 + int(index / max(total, 1) * 7))
            job.message = message
            session.commit()

        provider = build_tracked_summary_client(session, usage, guard_key=job.id)
        if job.summary_agent_mode == "smart":
            job.message = "正在判断怎样处理这条视频更合适"
            session.commit()
            result = run_summary_agent(
                session,
                provider,
                document,
                options,
                on_progress=progress,
            )
        else:
            result = generate_summary(
                provider,
                SummaryRequest(
                    options=options,
                    transcript=transcript,
                    title=document.title,
                    document_id=document.id,
                ),
                on_progress=progress,
            )
        # Agent 已经把核对作为自己的工具调用过了；标准链路或 Agent 回退仍需质量门
        if not result.agent_verified:
            result = self._review(
                session,
                options,
                result,
                title=job.summary_title or document.title,
                report=lambda value, message: self._report_job(session, job, value, message),
                label=f"任务 {job.id}",
                usage=usage,
                guard_key=job.id,
            )
        summary = save_summary(
            session,
            document=document,
            job=job,
            options=options,
            result=result,
            model=effective_summary_model(session),
            title=job.summary_title,
        )
        self._remember_summary(session, document, options, result)
        record_timing(session, job, "summarize", time.monotonic() - started)
        job.message = "总结文档生成完成"
        session.commit()

    def _transcript_text(self, document: Document) -> str:
        segments = [
            (segment.start_ms, segment.text)
            for segment in sorted(document.segments, key=lambda item: item.position)
        ]
        return transcript_with_timecodes(segments)

    @staticmethod
    def _remember_summary(
        session: Session,
        document: Document,
        options: SummaryOptions,
        result: SummaryResult,
    ) -> None:
        """把写作偏好和风险提示变成候选记忆，用户确认后才参与后续任务。"""

        try:
            propose_preference_memory(session, document.id, options)
            propose_risk_memory(session, document.id, result.review_note or "")
        except Exception as exc:  # noqa: BLE001 - 记忆写入失败不应让稿子失败
            logger.warning("任务记忆候选写入失败：%s", exc)

    @staticmethod
    def _documents_by_ids(session: Session, raw: str) -> list[Document]:
        try:
            ids = json.loads(raw)
        except ValueError:
            return []
        if not isinstance(ids, list):
            return []
        documents: list[Document] = []
        for document_id in ids:
            if not isinstance(document_id, str):
                continue
            document = session.get(Document, document_id)
            if document is not None and document.segments:
                documents.append(document)
        return documents

    @staticmethod
    def _report_job(session: Session, job: Job, progress: int, message: str) -> None:
        job.progress = max(0, min(99, progress))
        job.message = message
        session.commit()

    @staticmethod
    def _job_usage(session: Session, job: Job) -> TokenUsageTracker:
        def update(usage: TokenUsageTracker) -> None:
            job.prompt_tokens = usage.prompt_tokens
            job.completion_tokens = usage.completion_tokens
            session.commit()

        return TokenUsageTracker(on_change=update)

    @staticmethod
    def _batch_usage(session: Session, batch: JobBatch) -> TokenUsageTracker:
        def update(usage: TokenUsageTracker) -> None:
            batch.summary_prompt_tokens = usage.prompt_tokens
            batch.summary_completion_tokens = usage.completion_tokens
            session.commit()

        return TokenUsageTracker(on_change=update)

    def _target_documents(
        self, session: Session, summary: SummaryDocument
    ) -> list[Document]:
        """一份总结覆盖的素材视频，按最初写入的顺序。"""

        documents: list[Document] = []
        for link in sorted(summary.sources, key=lambda item: item.position):
            if any(item.id == link.document_id for item in documents):
                continue
            document = session.get(Document, link.document_id)
            if document is not None:
                documents.append(document)
        if not documents:
            document = session.get(Document, summary.document_id)
            if document is not None:
                documents.append(document)
        return documents

    def _summarize_into_existing(
        self,
        session: Session,
        job: Job,
        document: Document,
        options: SummaryOptions,
    ) -> SummaryDocument:
        """把这条视频并进一份已有总结：生成新稿，或覆盖原稿（留上一版）。"""

        target = (
            session.get(SummaryDocument, job.summary_target_id)
            if job.summary_target_id
            else None
        )
        if target is None:
            raise DeepSeekError(DeepSeekError.FAILED, "要并入的总结稿不存在或已被删除")
        sources = self._target_documents(session, target)
        if all(item.id != document.id for item in sources):
            sources.append(document)

        overwrite = job.summary_output == "overwrite"
        title = job.summary_title or (
            target.title if overwrite else f"{target.title}（合并）"
        )
        usage = self._job_usage(session, job)
        existing = target.content_markdown or ""
        digest_documents = [document] if existing.strip() else sources
        if job.summary_agent_mode == "smart":
            result = run_summary_agent(
                session,
                build_tracked_summary_client(session, usage, guard_key=job.id),
                digest_documents,
                options,
                title=title,
                existing_markdown=existing,
                on_progress=lambda value, _total, message: self._report_job(
                    session, job, value, message
                ),
            )
        else:
            result = self._generate_merged(
                session,
                options,
                digest_documents,
                existing_markdown=existing,
                title=title,
                report=lambda value, message: self._report_job(
                    session, job, value, message
                ),
                usage=usage,
                guard_key=job.id,
            )
        if not result.agent_verified:
            result = self._review(
                session,
                options,
                result,
                title=title,
                report=lambda value, message: self._report_job(
                    session, job, value, message
                ),
                label=f"任务 {job.id}",
                usage=usage,
                guard_key=job.id,
            )
        if overwrite:
            summary = overwrite_summary(
                session,
                target,
                result=result,
                options=options,
                sources=sources,
                model=effective_summary_model(session),
                title=job.summary_title,
            )
            self._remember_summary(session, sources[0], options, result)
            return summary
        summary = save_summary(
            session,
            document=sources[0],
            job=job,
            options=options,
            result=result,
            model=effective_summary_model(session),
            title=title,
            sources=sources,
        )
        self._remember_summary(session, sources[0], options, result)
        return summary

    def _generate_merged(
        self,
        session: Session,
        options: SummaryOptions,
        documents: list[Document],
        *,
        existing_markdown: str,
        title: str,
        report: Callable[[int, str], None],
        usage: TokenUsageTracker,
        guard_key: str | None = None,
    ) -> SummaryResult:
        materials = tuple(
            SourceMaterial(title=item.title, transcript=self._transcript_text(item))
            for item in documents
        )

        def progress(index: int, total: int, message: str) -> None:
            report(min(98, 90 + int(index / max(total, 1) * 8)), message)

        return generate_merged_summary(
            build_tracked_summary_client(session, usage, guard_key=guard_key),
            MergedSummaryRequest(
                options=options,
                sources=materials,
                title=title,
                existing_markdown=existing_markdown,
            ),
            on_progress=progress,
        )

    def _resume_batch_summaries(self) -> None:
        """找一个可以合并的批次：子任务全部结束、至少有一条成功、还没生成稿子。"""

        with SessionLocal() as session:
            batches = session.scalars(
                select(JobBatch)
                .options(selectinload(JobBatch.jobs))
                .where(
                    JobBatch.summary_mode == "merge",
                    JobBatch.summary_status == "pending",
                )
                .order_by(JobBatch.created_at.asc())
            ).all()
            ready_id = ""
            for batch in batches:
                if batch.control_status == "cancelled":
                    batch.summary_status = "none"
                    batch.summary_message = "批次已取消，未生成合并总结"
                    session.commit()
                    continue
                if batch.control_status == "paused":
                    continue
                if any(job.status in {"queued", "running"} for job in batch.jobs):
                    continue
                if not any(job.status == "completed" for job in batch.jobs):
                    if all(
                        job.status in {"failed", "cancelled"} for job in batch.jobs
                    ):
                        batch.summary_status = "failed"
                        batch.summary_message = "所有条目都失败了，无法生成合并总结"
                        session.commit()
                    continue
                ready_id = batch.id
                break
        if ready_id:
            self._run_batch_summary(ready_id)

    def _run_batch_summary(self, batch_id: str) -> None:
        """整批合并总结：挂在批次上执行，不额外造一条任务行。"""

        with SessionLocal() as session:
            batch = session.scalar(
                select(JobBatch)
                .options(selectinload(JobBatch.jobs))
                .where(JobBatch.id == batch_id)
            )
            if batch is None or batch.summary_status != "pending":
                return
            try:
                ensure_account_active(batch.id, force=True)
            except AccountBlocked as exc:
                batch.summary_status = "failed"
                batch.summary_progress = 100
                batch.summary_message = str(exc)[:500]
                session.commit()
                return
            batch.summary_status = "running"
            batch.summary_progress = 90
            batch.summary_message = "正在准备合并总结文档"
            session.commit()
            try:
                summary = self._merge_batch(session, batch)
            except Exception as exc:
                logger.exception("批次 %s 合并总结失败", batch_id)
                batch.summary_status = "failed"
                batch.summary_progress = 95
                batch.summary_message = str(exc)[:500]
                session.commit()
                return
            batch.summary_status = "done"
            batch.summary_progress = 100
            batch.summary_message = "合并总结文档已生成"
            batch.summary_document_id = summary.id
            session.commit()

    def _merge_batch(self, session: Session, batch: JobBatch) -> SummaryDocument:
        documents: list[Document] = []
        for job in sorted(batch.jobs, key=lambda item: item.batch_position or 0):
            if job.status != "completed" or not job.document_id:
                continue
            document = session.get(Document, job.document_id)
            if (
                document is not None
                and document.segments
                and all(item.id != document.id for item in documents)
            ):
                documents.append(document)
        if not documents:
            raise DeepSeekError(
                DeepSeekError.FAILED, "没有可合并的文案，请先重试失败的条目"
            )

        sample = next(
            (job for job in batch.jobs if job.summary_options),
            batch.jobs[0] if batch.jobs else None,
        )
        options = parse_summary_options(
            json.loads((sample.summary_options if sample else None) or "{}")
        )
        target = (
            session.get(SummaryDocument, batch.summary_target_id)
            if batch.summary_target_id
            else None
        )
        # 关系里保留全部素材（旧稿原有的 + 这批新增的），写稿时只提炼新增的那批
        sources = self._target_documents(session, target) if target else []
        for document in documents:
            if all(item.id != document.id for item in sources):
                sources.append(document)

        overwrite = target is not None and batch.summary_output == "overwrite"
        if batch.summary_title:
            title = batch.summary_title
        elif target is not None:
            title = target.title if overwrite else f"{target.title}（合并）"
        elif len(documents) == 1:
            title = documents[0].title
        else:
            title = f"{documents[0].title} 等 {len(documents)} 条视频"

        def report(value: int, message: str) -> None:
            batch.summary_progress = max(1, min(99, value))
            batch.summary_message = message[:500]
            session.commit()

        usage = self._batch_usage(session, batch)
        existing = target.content_markdown if target else ""
        # 有旧稿正文就只提炼这批新增视频；旧稿是空的就退回把所有素材再读一遍
        digest_documents = (
            documents if target is None or (existing or "").strip() else sources
        )
        if batch.summary_agent_mode == "smart":
            result = run_summary_agent(
                session,
                build_tracked_summary_client(session, usage, guard_key=batch.id),
                digest_documents,
                options,
                title=title,
                existing_markdown=existing or "",
                on_progress=lambda value, _total, message: report(value, message),
            )
        else:
            result = self._generate_merged(
                session,
                options,
                digest_documents,
                existing_markdown=existing or "",
                title=title,
                report=report,
                usage=usage,
                guard_key=batch.id,
            )
        if not result.agent_verified:
            result = self._review(
                session,
                options,
                result,
                title=title,
                report=report,
                label=f"批次 {batch.id}",
                usage=usage,
                guard_key=batch.id,
            )
        if target is not None and overwrite:
            summary = overwrite_summary(
                session,
                target,
                result=result,
                options=options,
                sources=sources,
                model=effective_summary_model(session),
                title=batch.summary_title,
            )
            self._remember_summary(session, sources[0], options, result)
            return summary
        summary = save_summary(
            session,
            document=sources[0] if sources else documents[0],
            job=None,
            options=options,
            result=result,
            model=effective_summary_model(session),
            title=title,
            sources=sources or documents,
        )
        self._remember_summary(
            session,
            sources[0] if sources else documents[0],
            options,
            result,
        )
        return summary

    def _review(
        self,
        session: Session,
        options: SummaryOptions,
        result: SummaryResult,
        *,
        title: str,
        report: Callable[[int, str], None],
        label: str,
        usage: TokenUsageTracker | None = None,
        guard_key: str | None = None,
    ) -> SummaryResult:
        """质量门：第二个模型对照素材审一遍，专查「漏」和「编」，有问题就改一版。

        这一步只做加法：审稿本身出任何问题（额度、网络、格式看不懂）都按原稿放行，
        已经写好的稿子不会因为审稿失败而作废。
        """

        if not settings.agent_review:
            return result

        provider = (
            build_tracked_summary_client(session, usage, guard_key=guard_key)
            if usage is not None
            else build_summary_client(session)
        )
        report(96, "正在审稿：对照素材检查有没有漏内容和编造")

        prompt_tokens = 0
        completion_tokens = 0
        try:
            verdict = review_summary(
                provider,
                options=options,
                material=result.material,
                markdown=result.markdown,
                title=title,
            )
        except AccountBlocked:
            raise
        except Exception as exc:  # noqa: BLE001 - 审稿不该把已经写好的稿子作废
            logger.warning("%s 审稿没做成：%s", label, exc)
            report(96, f"审稿没做成（{exc}），已按原稿保存")
            return replace(result, review_note=f"审稿没做成：{exc}")

        prompt_tokens += verdict.prompt_tokens
        completion_tokens += verdict.completion_tokens
        logger.info("%s %s", label, verdict.note)

        if verdict.passed:
            report(97, verdict.note)
            return replace(
                result,
                review_note=verdict.note,
                prompt_tokens=result.prompt_tokens + prompt_tokens,
                completion_tokens=result.completion_tokens + completion_tokens,
            )

        report(
            97,
            f"审稿发现 {len(verdict.issues)} 处问题，正在按清单改："
            + verdict.issues[0].line,
        )
        note = verdict.note
        try:
            draft = repair_summary(
                provider, options=options, markdown=result.markdown, issues=verdict.issues
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s 按审稿意见改稿没做成：%s", label, exc)
            report(97, f"改稿没做成（{exc}），已按原稿保存")
            return replace(
                result,
                review_note=f"{note}｜改稿没做成，保留原稿",
                prompt_tokens=result.prompt_tokens + prompt_tokens,
                completion_tokens=result.completion_tokens + completion_tokens,
            )

        prompt_tokens += draft.prompt_tokens
        completion_tokens += draft.completion_tokens
        if not keep_repaired(result.markdown, draft.markdown, sections=options.sections):
            # 改完反而更糟（多半是顺手删了内容）：保留原稿，但把审出的问题记下来
            logger.info("%s 改稿后缩水或丢章节，保留原稿", label)
            report(97, "改稿后内容反而变少，保留了原稿")
            return replace(
                result,
                review_note=f"{note}｜改稿后内容变少，保留原稿",
                prompt_tokens=result.prompt_tokens + prompt_tokens,
                completion_tokens=result.completion_tokens + completion_tokens,
            )

        report(98, "审稿完成：已按问题清单补上漏掉的、改掉没有依据的")
        return replace(
            result,
            markdown=draft.markdown,
            html=markdown_to_html(draft.markdown),
            review_note=f"{note}｜已按清单改好",
            prompt_tokens=result.prompt_tokens + prompt_tokens,
            completion_tokens=result.completion_tokens + completion_tokens,
        )

    def _extract(
        self,
        session: Session,
        job: Job,
        workspace: Path,
    ) -> tuple[list[TranscriptChunk], MediaInfo]:
        ensure_active(session, job)
        if job.source_type == "file":
            source = Path(job.source_value)
            if not source.is_file():
                raise MediaToolError("导入的本地文件不存在")
            info = probe_media(source)
            document = create_document(session, job, info)
            update_job(session, job, stage=JobStage.DOWNLOADING, progress=18, message="正在提取本地音轨")
            convert_started = time.monotonic()
            wav_path = convert_to_wav(source, workspace / "audio.wav")
            record_timing(session, job, "convert", time.monotonic() - convert_started)
            ensure_active(session, job)
            return self._transcribe(session, job, document, wav_path, info)

        if job.platform not in SUPPORTED_PLATFORMS:
            raise UnsupportedSource(
                "当前版本已接入本地文件、B站、抖音、快手、小红书和视频号，其他平台正在开发"
            )
        return self._extract_link(session, job, workspace)

    def _extract_link(
        self,
        session: Session,
        job: Job,
        workspace: Path,
    ) -> tuple[list[TranscriptChunk], MediaInfo]:
        """链接来源：凭据、解析、字幕、下载这几步的先后，由决策循环现场决定。

        以前这里是一串写死的 if：解析失败就兜底、下载失败就兜底，多一种情况就得改
        代码。现在换成「看状态挑下一步」——策略在 fetch_agent，工具在 _FetchTools，
        两步之间还能顺带重试与换招。
        """

        state = FetchState(
            platform=job.platform,
            fallback_only=job.platform in FALLBACK_ONLY_PLATFORMS,
            has_fallback_key=read_fallback_api_key(session) is not None,
            credential_needed=job.platform not in FALLBACK_ONLY_PLATFORMS,
            prefers_subtitles=bool(job.prefer_subtitle),
            platform_has_subtitles=job.platform in PLATFORM_SUBTITLE_PLATFORMS,
            credential_required=credential_required(job.platform),
            credential_acquire_available=can_acquire_credentials(job.platform),
            alt_ua_available=job.platform in UA_PLATFORMS,
            browser_resolve_available=job.platform in BROWSER_RESOLVE_PLATFORMS,
        )
        tools = _FetchTools(session, job, workspace, state)
        try:
            fetch_agent.run(
                state,
                # 工具清单在 fetch_agent，实现在这里；strict 保证两边对得上
                fetch_agent.toolbox_for(tools.table(), strict=True),
                check_active=lambda: ensure_active(session, job),
                on_step=tools.begin,
                handover=build_handover(session),
            )
            outcome = fetch_agent.finish(state, label=platform_label(job.platform))
            if state.handover_steps:
                # 看得见才有得排查：这一步是模型挑的，不是规则表挑的
                logger.info(
                    "任务 %s 规则表没辙，模型接手 %d 步：%s",
                    job.id,
                    state.handover_steps,
                    fetch_agent.describe_attempts(state),
                )
            if outcome.error is not None:
                logger.info(
                    "任务 %s 获取失败（%s）：走过 %s",
                    job.id,
                    job.platform,
                    fetch_agent.describe_attempts(state),
                )
                raise outcome.error

            if outcome.chunks is not None:
                job.transcript_source = "subtitle"
                update_job(
                    session, job, stage=JobStage.WRITING, progress=88, message="正在整理平台字幕"
                )
                return outcome.chunks, outcome.info

            # 拿到音轨的前提是先拿到作品信息，所以这几个都不该为空
            assert tools.document is not None and outcome.media is not None
            assert outcome.info is not None
            ensure_active(session, job)
            convert_started = time.monotonic()
            wav_path = convert_to_wav(outcome.media, workspace / "audio.wav")
            record_timing(session, job, "convert", time.monotonic() - convert_started)
            return self._transcribe(session, job, tools.document, wav_path, outcome.info)
        finally:
            # 下载这一段的总耗时写进任务，供下一次预估自我校准
            if state.download_seconds > 0:
                record_timing(session, job, "download", state.download_seconds)
            # Cookie 只在本次任务里短暂落盘，结束立即删除。
            if tools.cookie_file is not None:
                tools.cookie_file.unlink(missing_ok=True)

    def _transcribe(
        self,
        session: Session,
        job: Job,
        document: Document,
        wav_path: Path,
        info: MediaInfo,
    ) -> tuple[list[TranscriptChunk], MediaInfo]:
        job.transcript_source = "asr"
        # 用户在首页选了模型就用它；没选（旧任务或直接调接口）才按 mode 走
        model_id = job.requested_model_id
        accurate = (
            require_spec(model_id).engine == ModelEngine.FASTER_WHISPER
            if model_id
            else job.mode == ACCURATE_MODE
        )
        if accurate:
            chunks, duration = self._transcribe_accurate(session, job, wav_path, model_id)
        else:
            chunks, duration = self._transcribe_fast(session, job, wav_path, model_id)

        info.duration_seconds = duration or info.duration_seconds
        document.duration_seconds = info.duration_seconds
        record_timing(session, job, "audio_seconds", duration or 0.0)
        update_job(session, job, stage=JobStage.WRITING, progress=90, message="正在生成可编辑文案")
        return chunks, info

    def _transcribe_fast(
        self,
        session: Session,
        job: Job,
        wav_path: Path,
        model_id: str | None = None,
    ) -> tuple[list[TranscriptChunk], float]:
        spec, _model_dir = (
            ensure_model_ready(model_id, FAST_MODE_LABEL)
            if model_id
            else ensure_engine_ready(ModelEngine.SENSEVOICE, FAST_MODE_LABEL)
        )
        job.model_id = spec.id
        job.model_name = spec.name
        update_job(
            session,
            job,
            stage=JobStage.TRANSCRIBING,
            progress=58,
            message=f"正在使用 {spec.name} 识别",
        )

        def progress(current: int, total: int) -> None:
            ensure_active(session, job)
            ensure_account_active(job.id)
            value = 58 + int(current / max(total, 1) * 28)
            update_job(
                session,
                job,
                stage=JobStage.TRANSCRIBING,
                progress=value,
                message=f"正在识别语音（{current}/{total} 段）",
            )

        return transcriber.transcribe(wav_path, progress)

    def _transcribe_accurate(
        self,
        session: Session,
        job: Job,
        wav_path: Path,
        model_id: str | None = None,
    ) -> tuple[list[TranscriptChunk], float]:
        spec, model_dir = (
            ensure_model_ready(model_id, ACCURATE_MODE_LABEL)
            if model_id
            else ensure_engine_ready(ModelEngine.FASTER_WHISPER, ACCURATE_MODE_LABEL)
        )
        job.model_id = spec.id
        job.model_name = spec.name
        update_job(
            session,
            job,
            stage=JobStage.TRANSCRIBING,
            progress=55,
            message=f"正在用「{spec.name}」生成精准时间轴",
        )

        def progress(processed_ms: int, total_ms: int) -> None:
            ensure_active(session, job)
            ensure_account_active(job.id)
            value = 55 + int(processed_ms / max(total_ms, 1) * 33)
            update_job(
                session,
                job,
                stage=JobStage.TRANSCRIBING,
                progress=value,
                message=f"正在生成精准时间轴（{format_clock(processed_ms)}/{format_clock(total_ms)}）",
            )

        return whisper_engine.transcribe(wav_path, model_dir, progress)


local_worker = LocalWorker()
