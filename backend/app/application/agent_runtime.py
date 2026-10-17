"""共享 Agent 运行时：让模型在工具清单里自己选下一步。

这里不规定“先检索再写作”之类的固定顺序。运行时只负责：

1. 把目标、当前状态和工具说明交给模型；
2. 读取模型选出的一个结构化动作；
3. 校验动作、执行工具、把观察结果写回状态；
4. 在工具宣布完成、预算耗尽或模型连续给出非法动作时结束。

工具本身可以是确定性的。Agent 的关键在于控制流由当前观察决定，而不是由一条
预先写死的流水线决定。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.domain import AccountBlocked
from app.infrastructure.deepseek import Completion


class Provider(Protocol):
    def complete(
        self, system: str, user: str, *, max_tokens: int, temperature: float = 0.3
    ) -> Completion: ...


@dataclass(frozen=True, slots=True)
class ToolResult:
    """一次工具调用的结果。

    observation 回给模型看的简短事实；state_updates 写回 Agent 状态；
    data 是给上层代码用的结构化结果；done=True 表示这个动作可以结束本次任务。
    """

    observation: str
    state_updates: dict[str, Any] = field(default_factory=dict)
    data: dict[str, Any] = field(default_factory=dict)
    done: bool = False


@dataclass(frozen=True, slots=True)
class AgentTool:
    name: str
    label: str
    purpose: str
    run: Callable[[dict[str, Any]], ToolResult]


@dataclass(frozen=True, slots=True)
class AgentStep:
    index: int
    action: str
    label: str
    detail: str
    reason: str = ""
    from_model: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "action": self.action,
            "label": self.label,
            "detail": self.detail,
            "reason": self.reason,
            "from_model": self.from_model,
        }


@dataclass(frozen=True, slots=True)
class AgentOutcome:
    state: dict[str, Any]
    steps: list[AgentStep]
    result: dict[str, Any]
    finished: bool
    fallback_used: bool
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def trace(self) -> list[dict[str, Any]]:
        return [step.as_dict() for step in self.steps]


Fallback = Callable[[dict[str, Any]], ToolResult]


_JSON_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


def parse_action(text: str) -> dict[str, Any]:
    """从模型回复里取出一个动作；认不出来就返回空字典。"""

    cleaned = _JSON_FENCE.sub("", (text or "").strip())
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start < 0 or end <= start:
        return {}
    try:
        value = json.loads(cleaned[start : end + 1])
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


class AgentRuntime:
    """一个最小但完整的 Agent 循环。"""

    def __init__(
        self,
        provider: Provider,
        tools: Sequence[AgentTool],
        *,
        system: str,
        max_steps: int = 8,
        max_tokens: int = 1400,
    ) -> None:
        self.provider = provider
        self.tools = {tool.name: tool for tool in tools}
        self.system = system
        self.max_steps = max(1, max_steps)
        self.max_tokens = max_tokens
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def _catalog(self) -> str:
        return "\n".join(
            f"- {tool.name}：{tool.label}。{tool.purpose}"
            for tool in self.tools.values()
        )

    def _prompt(self, goal: str, state: dict[str, Any], remaining: int) -> tuple[str, str]:
        observations = state.get("observations") or []
        recent = "\n".join(f"- {item}" for item in observations[-12:])
        state_view = {
            key: value
            for key, value in state.items()
            if key not in {"observations"}
        }
        user = "\n".join(
            [
                f"目标：{goal}",
                "",
                "可用工具：",
                self._catalog(),
                "",
                "当前状态（JSON）：",
                json.dumps(state_view, ensure_ascii=False, default=str),
                "",
                "最近观察：",
                recent or "（还没有执行任何工具）",
                "",
                f"剩余步数：{remaining}。",
                "每一步只输出一个 JSON 对象，格式：",
                '{"action":"工具名","args":{},"reason":"为什么选这一步"}',
                "只能选上面列出的工具，不能发明动作。需要结束时选择带完成语义的工具。",
                "如果当前信息不足，先选择能补足信息的工具；不要按固定顺序机械执行。",
            ]
        )
        return self.system, user

    def _call(self, goal: str, state: dict[str, Any], remaining: int) -> dict[str, Any]:
        system, user = self._prompt(goal, state, remaining)
        completion = self.provider.complete(
            system,
            user,
            max_tokens=self.max_tokens,
            temperature=0.1,
        )
        self.prompt_tokens += completion.prompt_tokens
        self.completion_tokens += completion.completion_tokens
        return parse_action(completion.text)

    def run(
        self,
        *,
        goal: str,
        state: dict[str, Any],
        fallback: Fallback | None = None,
    ) -> AgentOutcome:
        current = dict(state)
        observations = list(current.get("observations") or [])
        steps: list[AgentStep] = []
        invalid = 0

        for index in range(1, self.max_steps + 1):
            remaining = self.max_steps - index + 1
            try:
                action = self._call(goal, current, remaining)
            except AccountBlocked:
                raise
            except Exception as exc:  # noqa: BLE001 - 模型失败应交给回退路径
                observations.append(f"模型调用失败：{exc}")
                steps.append(
                    AgentStep(
                        index=len(steps) + 1,
                        action="model_error",
                        label="处理中断",
                        detail="处理服务暂时没有响应，已停止自主处理。",
                        from_model=False,
                    )
                )
                break

            name = str(action.get("action") or "").strip()
            args = action.get("args")
            if not isinstance(args, dict):
                args = {}
            reason = str(action.get("reason") or "").strip()

            if not name or name not in self.tools:
                invalid += 1
                observations.append(f"动作不合法：{name or '空动作'}")
                steps.append(
                    AgentStep(
                        index=len(steps) + 1,
                        action=name or "invalid",
                        label="重新尝试",
                        detail="没有找到合适的下一步，正在重新判断。",
                        reason=reason,
                    )
                )
                if invalid >= 2:
                    break
                current["observations"] = observations
                continue

            invalid = 0
            tool = self.tools[name]
            try:
                result = tool.run(args)
            except AccountBlocked:
                raise
            except Exception as exc:  # noqa: BLE001 - 工具失败是 Agent 可观察的事实
                result = ToolResult(
                    observation=f"工具执行失败：{exc}",
                    state_updates={"last_error": str(exc)},
                )
            observations.append(f"{tool.label}：{result.observation}")
            current.update(result.state_updates)
            current["observations"] = observations
            steps.append(
                AgentStep(
                    index=len(steps) + 1,
                    action=name,
                    label=tool.label,
                    detail=result.observation,
                    reason=reason,
                )
            )
            if result.done:
                return AgentOutcome(
                    state=current,
                    steps=steps,
                    result=result.data,
                    finished=True,
                    fallback_used=False,
                    prompt_tokens=self.prompt_tokens,
                    completion_tokens=self.completion_tokens,
                )

        if fallback is not None:
            try:
                result = fallback(current)
            except AccountBlocked:
                raise
            except Exception as exc:  # noqa: BLE001 - 回退也失败时保留结构化结论
                result = ToolResult(
                    observation=f"回退失败：{exc}",
                    data={"error": str(exc)},
                )
            steps.append(
                AgentStep(
                    index=len(steps) + 1,
                    action="fallback",
                    label="改用基础方式",
                    detail=result.observation,
                    from_model=False,
                )
            )
            return AgentOutcome(
                state=current,
                steps=steps,
                result=result.data,
                finished=result.done,
                fallback_used=True,
                prompt_tokens=self.prompt_tokens,
                completion_tokens=self.completion_tokens,
            )

        return AgentOutcome(
            state=current,
            steps=steps,
            result={},
            finished=False,
            fallback_used=False,
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
        )
