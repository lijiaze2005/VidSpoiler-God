"""获取阶段的决策循环：把「凭据/解析/字幕/下载/兜底」从写死的 if 链
改成「看状态挑下一步、执行、记下结果、再判断」。

分工上刻意切成两半：

- 本模块只管**决策**。FetchState 是纯数据，choose() 是纯函数，不碰网络也不碰
  数据库，所以策略可以脱离真实平台单独测；
- 真正动手的活儿（解析、下载、读凭据）由 worker 通过动作表注入——现有测试都是往
  worker 的模块属性上打桩的，工具留在那边，桩位才不用改。

想加一种新「招数」＝ 加一个动作 + 在 choose() 里加一条规则，不用动流程骨架。
失败也不再是「一失败就下结论」：动作把原因记进 state，由策略决定还有没有下一招，
实在没招了才由 finish() 归纳成一条错误抛给上层。
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from app.application.toolbox import Tool, Toolbox, ToolSpec
from app.domain import JobStage, MediaInfo, TranscriptChunk
from app.infrastructure.credential_store import CredentialError
from app.infrastructure.fallback_api import FallbackMedia
from app.infrastructure.platform_media import PlatformError

logger = logging.getLogger(__name__)

# 动作名：既是策略表的取值，也是日志与任务提示里的说法
CREDENTIAL = "credential"
CREDENTIAL_ACQUIRE = "credential_acquire"
RESOLVE = "resolve"
RESOLVE_ALT_UA = "resolve_alt_ua"
BROWSER_RESOLVE = "browser_resolve"
FALLBACK_RESOLVE = "fallback_resolve"
SUBTITLE_API = "subtitle_api"
SUBTITLE_YTDLP = "subtitle_ytdlp"
DOWNLOAD = "download"
DOWNLOAD_ALT_UA = "download_alt_ua"
FALLBACK_DOWNLOAD = "fallback_download"
FALLBACK_ALT = "fallback_alt"

# 工具清单：获取阶段的全部招数。名字与说明在这里定，实现由 worker 提供——
# 「叫什么、干什么、什么时候值得用、进度走到哪」都跟着清单走，不再散在流程代码里。
FETCH_TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        CREDENTIAL,
        "读取平台凭据",
        "重新读取本机保存的平台凭据（换过 Windows 账号或文件损坏时值得再试）",
        6,
        JobStage.RESOLVING,
    ),
    ToolSpec(
        CREDENTIAL_ACQUIRE,
        "自动获取访问权限",
        "自己开一个本机浏览器去拿这个平台的游客访问凭据（用户不用操作，通常 10~40 秒）",
        8,
        JobStage.RESOLVING,
    ),
    ToolSpec(
        RESOLVE,
        "本机解析",
        "再解析一次作品链接，拿标题、时长与直链",
        10,
        JobStage.RESOLVING,
    ),
    ToolSpec(
        RESOLVE_ALT_UA,
        "换一版 UA 再解析",
        "换一版移动端 UA 重新解析：平台风控常按 UA 分组，换个身份就可能放行",
        12,
        JobStage.RESOLVING,
    ),
    ToolSpec(
        BROWSER_RESOLVE,
        "用本机浏览器读作品页",
        "用本机浏览器打开作品页直接读数据（真实指纹，风控基本不拦；目前只有小红书有这条解析逻辑）",
        14,
        JobStage.RESOLVING,
    ),
    ToolSpec(
        FALLBACK_RESOLVE,
        "兜底解析",
        "改用第三方兜底解析接口，能拿到一条新的直链",
        35,
        JobStage.RESOLVING,
    ),
    ToolSpec(
        FALLBACK_ALT,
        "换兜底端点重试",
        "让兜底网关换一个端点重新解析：专属端点报 502 时聚合端点往往还行，拿到的是新直链",
        38,
        JobStage.RESOLVING,
    ),
    ToolSpec(
        SUBTITLE_API,
        "平台字幕",
        "读平台字幕（只有 B 站有）：拿到字幕就不必下载音轨",
        15,
        JobStage.FETCHING_SUBTITLE,
    ),
    ToolSpec(
        SUBTITLE_YTDLP,
        "下载器字幕",
        "让下载器再试一次读字幕",
        16,
        JobStage.FETCHING_SUBTITLE,
    ),
    ToolSpec(
        DOWNLOAD,
        "下载音轨",
        "下载音轨。平台风控是概率性的，失败之后隔一会儿再试往往就通了",
        25,
        JobStage.DOWNLOADING,
    ),
    ToolSpec(
        DOWNLOAD_ALT_UA,
        "换一版 UA 再下载",
        "换一版移动端 UA 重新下载",
        30,
        JobStage.DOWNLOADING,
    ),
    ToolSpec(
        FALLBACK_DOWNLOAD,
        "下载兜底直链",
        "用兜底接口刚给的那条直链下载（直链带时效签名，过期就得重新解析）",
        40,
        JobStage.DOWNLOADING,
    ),
)

_SPECS_BY_NAME = {spec.name: spec for spec in FETCH_TOOL_SPECS}
ACTION_LABELS = {spec.name: spec.label for spec in FETCH_TOOL_SPECS}
ACTION_HINTS = {spec.name: spec.purpose for spec in FETCH_TOOL_SPECS}
ACTION_PROGRESS = {spec.name: spec.progress for spec in FETCH_TOOL_SPECS}
ACTION_STAGES = {spec.name: spec.stage for spec in FETCH_TOOL_SPECS}

# 循环的步数上限：决策再自由，也不能没完没了。正常路径最多用掉 8 步。
MAX_STEPS = 12
# 风控是概率性的：主链路下载失败允许原地再试一次，再考虑兜底
MAX_DOWNLOAD_ATTEMPTS = 2
# 一张兜底直链只试一次；它带时效签名，失败就重新解析拿新的
MAX_FALLBACK_DOWNLOADS = 1
MAX_FALLBACK_RESOLVES = 2
# 规则表没辙时，模型最多接管几步。它每一步都要多花一次调用，所以卡得很紧
MAX_HANDOVER_STEPS = 3


@dataclass(slots=True)
class FetchState:
    """决策所需的全部事实：策略只看它，工具只写它。"""

    # 任务本身的属性（开工前就定下来的）
    platform: str
    fallback_only: bool = False
    has_fallback_key: bool = False
    credential_needed: bool = True
    prefers_subtitles: bool = False
    platform_has_subtitles: bool = False
    # 凭据是必需的（抖音）／可以用浏览器自动获取／这台机器上有没有可用的浏览器
    credential_required: bool = False
    credential_acquire_available: bool = False
    # 换一版 UA、用浏览器读页面这两招能不能用
    alt_ua_available: bool = False
    browser_resolve_available: bool = False

    # 执行过程（由工具写回）
    attempts: list[str] = field(default_factory=list)
    credential_tried: bool = False
    cookie_ready: bool = False
    credential_error: Exception | None = None
    credential_acquire_tried: bool = False
    credential_acquire_error: Exception | None = None
    credential_acquired: bool = False
    info: MediaInfo | None = None
    resolve_attempts: int = 0
    resolve_error: Exception | None = None
    resolve_alt_ua_tried: bool = False
    browser_resolve_tried: bool = False
    fallback_media: FallbackMedia | None = None
    fallback_error: Exception | None = None
    fallback_resolve_count: int = 0
    fallback_alt_tried: bool = False
    subtitle_attempts: int = 0
    chunks: list[TranscriptChunk] | None = None
    media: Path | None = None
    download_attempts: int = 0
    download_error: Exception | None = None
    download_alt_ua_tried: bool = False
    fallback_download_attempts: int = 0
    fallback_download_error: Exception | None = None
    download_seconds: float = 0.0
    # 模型接管的痕迹：一个任务最多接管一次，接管期间挑了几步
    handover_used: bool = False
    handover_steps: int = 0

    @property
    def done(self) -> bool:
        """已经拿到字幕或音轨文件，不需要再动了。"""

        return self.chunks is not None or self.media is not None


def choose(state: FetchState) -> str | None:
    """看一眼现在的状态，决定下一步做哪个动作；返回 None 表示没有下一招了。

    规则按优先级从上往下看，命中即返回。顺序本身就是要紧的逻辑：
    先用本机的招数（读凭据），再用网络（解析、字幕、下载），兜底排在最后。
    """

    # ① 兜底专属平台（视频号）：本机没有方案，只有兜底这一条路
    if state.fallback_only:
        if state.info is None:
            if state.has_fallback_key and state.fallback_resolve_count == 0:
                return FALLBACK_RESOLVE
            return None
        return _choose_audio(state)

    # ② 凭据：先读本机存着的（不发请求，零成本）。读不到不致命，接着往下走
    if state.credential_needed and not state.credential_tried:
        return CREDENTIAL

    # ③ 凭据是必需的、本机又没有：自己动手去取一次（用户不用操作）
    if (
        state.credential_required
        and not state.cookie_ready
        and state.credential_acquire_available
        and not state.credential_acquire_tried
    ):
        return CREDENTIAL_ACQUIRE

    # ④ 作品信息：还没解析出来
    if state.info is None:
        # 刚自动拿到新凭据时，允许用新身份把解析重来一次
        attempts_allowed = 2 if state.credential_acquired else 1
        if state.resolve_attempts < attempts_allowed and state.credential_error is None:
            return RESOLVE
        # 解析这条路上还有没试过的招（换 UA、取凭据、开浏览器、换网关）
        return _choose_resolve_recovery(state)

    # ⑤ 字幕优先：能读到平台字幕就不必下音轨
    if (
        state.chunks is None
        and state.media is None
        and state.prefers_subtitles
        and state.platform_has_subtitles
    ):
        if state.subtitle_attempts == 0:
            return SUBTITLE_API
        if state.subtitle_attempts == 1:
            return SUBTITLE_YTDLP

    # ⑥ 音轨
    return _choose_audio(state)


def _choose_resolve_recovery(state: FetchState) -> str | None:
    """解析没成时的补充招数：先换个身份，再动用浏览器，最后才换网关。"""

    # 换一版 UA 再解析：最便宜、不弹窗的一招，放在最前面
    if state.alt_ua_available and not state.resolve_alt_ua_tried and state.resolve_error is not None:
        return RESOLVE_ALT_UA
    # 身份不够（要求登录 / 凭据失效 / 凭据读不出来）：自己去取一次游客凭据
    if (
        state.credential_acquire_available
        and not state.credential_acquire_tried
        and _needs_credential(state)
    ):
        return CREDENTIAL_ACQUIRE
    # 用本机浏览器打开作品页直接读（目前只有小红书有这条解析逻辑）
    if state.browser_resolve_available and not state.browser_resolve_tried:
        return BROWSER_RESOLVE
    if state.has_fallback_key and state.fallback_resolve_count == 0:
        return FALLBACK_RESOLVE
    if state.has_fallback_key and not state.fallback_alt_tried:
        return FALLBACK_ALT
    return None


def _needs_credential(state: FetchState) -> bool:
    """现在的失败是不是「身份不够」造成的。"""

    if state.credential_error is not None:
        return True
    return is_credential_problem(state.resolve_error)


def is_credential_problem(exc: Exception | None) -> bool:
    """这条错误是不是「需要凭据 / 凭据失效」类的。"""

    if exc is None:
        return False
    if isinstance(exc, CredentialError):
        return True
    return getattr(exc, "code", "") in {"COOKIE_REQUIRED", "COOKIE_INVALID"}


def _choose_audio(state: FetchState) -> str | None:
    """音轨这一段：主链路 → 换一版 UA → 兜底网关。"""

    if state.media is not None or state.chunks is not None:
        return None

    if state.fallback_media is not None:
        if state.fallback_download_attempts < MAX_FALLBACK_DOWNLOADS:
            return FALLBACK_DOWNLOAD
        if state.has_fallback_key and state.fallback_resolve_count < MAX_FALLBACK_RESOLVES:
            return FALLBACK_RESOLVE
        if state.has_fallback_key and not state.fallback_alt_tried:
            return FALLBACK_ALT
        return None

    if state.download_attempts < MAX_DOWNLOAD_ATTEMPTS:
        return DOWNLOAD
    if state.alt_ua_available and not state.download_alt_ua_tried:
        return DOWNLOAD_ALT_UA
    if state.has_fallback_key and state.fallback_resolve_count == 0:
        return FALLBACK_RESOLVE
    return None


@dataclass(slots=True)
class Handover:
    """规则表挑不出招时，把方向盘交给模型的接口。

    decide 由调用方注入（真实实现会去调大模型，测试里给个假的）：输入当前状态和
    可挑的动作，返回动作名；返回 None 表示它也说不出该干什么。
    """

    decide: Callable[[FetchState, list[str]], str | None]
    max_steps: int = MAX_HANDOVER_STEPS


def toolbox_for(
    handlers: Mapping[str, Callable[[FetchState], None]],
    *,
    strict: bool = False,
) -> Toolbox:
    """把「实现」配到工具清单上，组装出一个工具箱。

    strict=True 要求清单里的每个动作都有实现（worker 用这个）：少写一个实现会当场
    报错，而不是等某天任务正好走到那一步才发现。
    """

    if strict:
        missing = [spec.name for spec in FETCH_TOOL_SPECS if spec.name not in handlers]
        if missing:
            raise KeyError(f"这些动作还没有实现：{'、'.join(missing)}")
    return Toolbox(
        [
            Tool(spec=_SPECS_BY_NAME[name], run=handler)
            for name, handler in handlers.items()
            if name in _SPECS_BY_NAME
        ]
    )


@dataclass(frozen=True, slots=True)
class Step:
    """一步操作，用来在界面上告诉用户「现在在做什么、第几步」。"""

    index: int
    action: str
    label: str
    from_model: bool


def run(
    state: FetchState,
    toolbox: Toolbox,
    *,
    check_active: Callable[[], None] | None = None,
    on_step: Callable[[Step], None] | None = None,
    max_steps: int = MAX_STEPS,
    handover: Handover | None = None,
) -> FetchState:
    """按策略表一步步执行，直到拿到结果、没有下一招或步数用尽。

    check_active 由调用方注入（任务被取消时抛错），保证每一步之间都能中断。
    on_step 每一步开工前回调一次：调用方用它把「正在进行什么环节」写给用户看。
    handover 是「规则表走到头」时的后手：请模型接着挑，最多 Handover.max_steps 步；
    它挑不出来、胡说或者报错，都原地回到规则表，所以怎么都不会比没有它更糟。
    """

    handover_left = 0
    for _ in range(max_steps):
        if check_active is not None:
            check_active()
        if state.done:
            # 目标已经拿到（字幕或音轨），后面的招数一个都不用再试
            break

        picked_by_model = False
        action: str | None = None

        # 接管期间：每一步都听模型的
        if handover_left > 0 and handover is not None:
            handover_left -= 1
            action = ask_model(state, toolbox, handover)
            picked_by_model = action is not None
            if action is None:
                handover_left = 0  # 它说不出下一步：立刻交回规则表

        if action is None:
            action = choose(state)

        # 规则表走到头了：请模型接手（一个任务只接手一次）
        if action is None and handover is not None and not state.handover_used:
            action = ask_model(state, toolbox, handover)
            picked_by_model = action is not None
            if action is not None:
                state.handover_used = True
                handover_left = handover.max_steps - 1

        if action is None:
            break

        state.attempts.append(action)
        if picked_by_model:
            state.handover_steps += 1
        if on_step is not None:
            on_step(
                Step(
                    index=len(state.attempts),
                    action=action,
                    label=ACTION_LABELS.get(action, action),
                    from_model=picked_by_model,
                )
            )
        toolbox.run(action, state)
    return state


def ask_model(
    state: FetchState,
    toolbox: Toolbox,
    handover: Handover,
) -> str | None:
    """请模型挑一个动作。

    它没吭声、胡说、或者调用失败，都算「说不出」，交回规则表——模型这条路不该把
    任务拖垮，也不该让结果比没有它更糟。
    """

    candidates = toolbox.names()
    try:
        reply = handover.decide(state, candidates)
    except Exception as exc:  # noqa: BLE001 - 兜底路径上的任何异常都不该外抛
        logger.warning("接管没成功（%s）：%s", state.platform, exc)
        return None
    chosen = _pick_action(reply or "", candidates)
    if chosen is None:
        logger.info("接管：模型没给出可用的动作（原话：%s）", (reply or "").strip()[:80])
        return None
    logger.info("接管：模型选择「%s」", ACTION_LABELS[chosen])
    return chosen


def _pick_action(reply: str, candidates: Sequence[str]) -> str | None:
    """从模型回话里认出动作名。

    允许它多写几个字（「download：再试一次」），只要动作名出现就算数；认不出来就
    不认——宁可回落到规则表，也不猜。
    """

    text = reply.strip().lower()
    for name in candidates:
        if re.search(rf"(?<![a-z_]){re.escape(name)}(?![a-z_])", text):
            return name
    return None


@dataclass(frozen=True, slots=True)
class FetchOutcome:
    """循环跑完之后交给调用方的东西：要么字幕，要么音轨文件，要么一条错误。"""

    info: MediaInfo | None = None
    chunks: list[TranscriptChunk] | None = None
    media: Path | None = None
    error: Exception | None = None


def finish(state: FetchState, *, label: str) -> FetchOutcome:
    """把最终状态归纳成「拿到了什么」或「该报什么错」。"""

    if state.chunks is not None:
        return FetchOutcome(info=state.info, chunks=state.chunks)
    if state.media is not None:
        return FetchOutcome(info=state.info, media=state.media)
    return FetchOutcome(info=state.info, error=failure(state, label=label))


def failure(state: FetchState, *, label: str) -> Exception:
    """没有出路时该报什么错。

    原则与改造前一致：主链路的原因最具体，放前面；兜底的原因跟在后面；
    错误码沿用主链路那条——前端的引导逻辑依赖它（比如 COOKIE_REQUIRED 会提示去配凭据）。
    """

    # 视频号这类平台只有兜底一条路：没配 Key 时给可操作的提示，
    # 而不是伪装成「暂不支持」
    if state.fallback_only and not state.has_fallback_key:
        return PlatformError(
            f"{label}需要通过兜底解析接口提取：请在「设置」页填写 API Key 后重试"
        )
    if state.fallback_only and state.info is None and state.fallback_error is not None:
        return PlatformError(f"{label}处理失败：{state.fallback_error}")

    # 主链路三个阶段的失败原因：谁先出问题，谁就是主因
    cause = state.credential_error or state.resolve_error or state.download_error
    if cause is not None:
        parts = [str(cause)]
        if state.fallback_error is not None:
            parts.append(f"兜底解析也没成功：{state.fallback_error}")
        hint = credential_hint(state) if is_credential_problem(cause) else ""
        if hint:
            parts.append(hint)
        if len(parts) > 1:
            # 用原异常的类型重建，保留 COOKIE_REQUIRED 这类错误码（前端据此给操作引导）
            return type(cause)("；".join(parts))
        return cause
    if state.fallback_download_error is not None:
        return PlatformError(str(state.fallback_download_error))
    return PlatformError(f"{label}处理失败：没有可用的获取方式")


def credential_hint(state: FetchState) -> str:
    """需要用户动手时，把「去哪儿、点什么」写清楚。

    自动获取试过但没成，就把失败原因一并带上——用户才知道该装浏览器还是该扫码。
    """

    if state.credential_acquire_error is None:
        return ""
    return (
        f"自动获取访问权限没成功（{state.credential_acquire_error}）；"
        "请到「平台连接」页点「一键获取访问权限」，"
        "要看登录可见的内容再点「用浏览器登录」扫码"
    )


def describe_attempts(state: FetchState) -> str:
    """把走过的路串成一句话，给日志和任务提示用。"""

    if not state.attempts:
        return "没有可尝试的方式"
    return "、".join(ACTION_LABELS.get(item, item) for item in state.attempts)


_DECISION_SYSTEM = (
    "你是本地视频文案工具的调度助手。现在任务卡住了，你只能从给定动作里挑一个"
    "继续做，不能发明新动作，也不要写别的解释。"
)


def decision_prompt(state: FetchState, candidates: Sequence[str]) -> tuple[str, str]:
    """把当前状态与可挑的动作写成给模型看的一段话（纯字符串，方便单独测）。"""

    lines = [f"任务平台：{state.platform}", "当前情况："]
    lines.extend(f"- {item}" for item in describe_state(state))
    lines.extend(["", "可以挑的动作："])
    lines.extend(f"- {name}：{ACTION_HINTS.get(name, '')}" for name in candidates)
    lines.extend(
        [
            "",
            "只回一个动作名（不要解释、不要标点）。这些动作都没法推进时，回 none。",
        ]
    )
    return _DECISION_SYSTEM, "\n".join(lines)


def describe_state(state: FetchState) -> list[str]:
    """把状态拆成给人（和模型）看的事实清单。"""

    facts: list[str] = []
    facts.append("作品信息：" + ("已拿到" if state.info is not None else "还没拿到"))
    if state.info is not None:
        facts.append(f"标题：{state.info.title}")
    if state.fallback_only:
        facts.append("这个平台本机没有解析方案，只能走兜底解析接口")
    elif not state.credential_needed:
        facts.append("这个平台不需要访问凭据")
    elif state.cookie_ready:
        facts.append("平台凭据：已读到")
    elif state.credential_error is not None:
        facts.append(f"平台凭据：读不到（{state.credential_error}）")
    else:
        facts.append("平台凭据：还没读")
    facts.append("兜底解析接口：" + ("已配置" if state.has_fallback_key else "没配置"))
    if state.credential_acquire_available and not state.credential_acquire_tried:
        facts.append("可以用本机浏览器自动获取这个平台的访问凭据（不需要用户操作）")
    elif state.credential_acquire_error is not None:
        facts.append(f"已经试着自动获取过访问凭据，没成（{state.credential_acquire_error}）")
    if state.alt_ua_available and not state.resolve_alt_ua_tried:
        facts.append("还没试过「换一版移动端 UA 重新解析」")
    if state.browser_resolve_available and not state.browser_resolve_tried:
        facts.append("还没试过「用本机浏览器打开作品页直接读数据」")
    if state.platform_has_subtitles and state.prefers_subtitles:
        facts.append(f"平台字幕：试过 {state.subtitle_attempts} 次，还没拿到")
    if state.fallback_resolve_count or state.fallback_error is not None:
        detail = f"兜底解析：试过 {state.fallback_resolve_count} 次"
        if state.fallback_error is not None:
            detail += f"，最近一次没成（{state.fallback_error}）"
        facts.append(detail)
    facts.append(
        f"下载音轨：主链路试过 {state.download_attempts} 次，"
        f"兜底直链试过 {state.fallback_download_attempts} 次"
    )
    if state.download_error is not None:
        facts.append(f"最近一次下载没成的原因：{state.download_error}")
    if state.fallback_download_error is not None:
        facts.append(f"最近一次兜底直链下载没成的原因：{state.fallback_download_error}")
    if state.media is not None:
        facts.append("音轨：已经拿到")
    if state.chunks is not None:
        facts.append("字幕：已经拿到")
    if state.attempts:
        facts.append("已经走过的路：" + describe_attempts(state))
    return facts
