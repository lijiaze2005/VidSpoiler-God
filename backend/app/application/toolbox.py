"""工具层：把「系统会做的事」做成一份可列举、可被挑选的清单。

要让 agent 会挑工具，光有函数不够，还得说清楚三件事：它叫什么、干什么、什么时候
值得用。ToolSpec 就是这三件事的载体；Toolbox 把「说明」和「实现」绑在一起；
决策循环只认 Toolbox，不认任何具体的函数名。

好处有两个：

- 新增一种招数 = 写一个实现 + 在清单里加一条简历，策略表与流水线都不用动；
- 说明与实现能对得上：worker 组装工具箱时要求「清单里有的，实现也必须给」，
  少写一个会当场报错，而不是等某天任务正好走到那一步才发现。

获取阶段是第一个工具组（简历见 fetch_agent.FETCH_TOOL_SPECS，实现在 worker 里）；
以后要让别的阶段也能被挑，就再注册一组，决策循环不用改。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """一个动作的简历。"""

    name: str
    label: str
    # 给模型看的一句话：什么时候值得用这一招
    purpose: str
    # 走到这一步时，进度条至少该到哪
    progress: int
    # 界面上算哪个阶段（app.domain.JobStage 的取值）
    stage: str


@dataclass(frozen=True, slots=True)
class Tool:
    """简历 + 实现。`run` 拿当前状态，做完把结果写回状态里。"""

    spec: ToolSpec
    run: Callable[[Any], None]

    @property
    def name(self) -> str:
        return self.spec.name


class Toolbox:
    """一组工具：能列目录、能交给决策循环执行。"""

    def __init__(self, tools: Sequence[Tool]) -> None:
        self._tools: dict[str, Tool] = {tool.name: tool for tool in tools}

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def specs(self) -> list[ToolSpec]:
        return [tool.spec for tool in self._tools.values()]

    def labels(self) -> dict[str, str]:
        return {name: tool.spec.label for name, tool in self._tools.items()}

    def purposes(self) -> dict[str, str]:
        return {name: tool.spec.purpose for name, tool in self._tools.items()}

    def progress(self) -> dict[str, int]:
        return {name: tool.spec.progress for name, tool in self._tools.items()}

    def stages(self) -> dict[str, str]:
        return {name: tool.spec.stage for name, tool in self._tools.items()}

    def catalog(self) -> list[dict[str, object]]:
        """目录：给人看、也给模型看（不含实现）。"""

        return [
            {
                "name": tool.spec.name,
                "label": tool.spec.label,
                "purpose": tool.spec.purpose,
                "progress": tool.spec.progress,
                "stage": tool.spec.stage,
            }
            for tool in self._tools.values()
        ]

    def run(self, name: str, state: Any) -> None:
        """执行一个动作。没注册过的名字属于代码错误，不能装作没事。"""

        tool = self._tools.get(name)
        if tool is None:
            raise KeyError(f"没有注册的动作：{name}")
        tool.run(state)
