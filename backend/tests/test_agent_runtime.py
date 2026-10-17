import json

from app.application.agent_runtime import AgentRuntime, AgentTool, ToolResult
from app.infrastructure.deepseek import Completion


class ScriptedProvider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, system, user, *, max_tokens, temperature=0.3):
        self.calls.append((system, user))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Completion(text=reply, prompt_tokens=10, completion_tokens=4)


def action(name, **args):
    return json.dumps(
        {"action": name, "args": args, "reason": "测试选择"},
        ensure_ascii=False,
    )


def test_runtime_executes_model_selected_tools_and_stops_on_done():
    provider = ScriptedProvider([action("inspect"), action("finish", value="ok")])
    tools = [
        AgentTool(
            "inspect",
            "查看",
            "查看当前素材",
            lambda _args: ToolResult(
                observation="看到 2 段素材",
                state_updates={"inspected": True},
            ),
        ),
        AgentTool(
            "finish",
            "结束",
            "带着结果结束",
            lambda args: ToolResult(
                observation=f"提交 {args['value']}",
                data={"value": args["value"]},
                done=True,
            ),
        ),
    ]
    runtime = AgentRuntime(provider, tools, system="测试 Agent", max_steps=4)
    outcome = runtime.run(goal="测试目标", state={"facts": []}, fallback=None)

    assert outcome.finished is True
    assert outcome.fallback_used is False
    assert outcome.result == {"value": "ok"}
    assert outcome.state["inspected"] is True
    assert [step.action for step in outcome.steps] == ["inspect", "finish"]
    assert outcome.prompt_tokens == 20
    assert "测试目标" in provider.calls[0][1]


def test_runtime_lets_agent_recover_from_invalid_action():
    provider = ScriptedProvider(
        [
            "这不是 JSON",
            action("finish", value="recovered"),
        ]
    )
    tool = AgentTool(
        "finish",
        "结束",
        "结束任务",
        lambda args: ToolResult(
            observation="完成",
            data={"value": args["value"]},
            done=True,
        ),
    )
    outcome = AgentRuntime(provider, [tool], system="测试 Agent").run(
        goal="恢复", state={}, fallback=None
    )

    assert outcome.finished is True
    assert outcome.result["value"] == "recovered"
    assert any(step.label == "重新尝试" for step in outcome.steps)


def test_runtime_returns_tool_error_to_agent_and_continues():
    provider = ScriptedProvider([action("broken"), action("finish", value="after-error")])
    tools = [
        AgentTool(
            "broken",
            "会失败",
            "故意失败",
            lambda _args: (_ for _ in ()).throw(RuntimeError("工具坏了")),
        ),
        AgentTool(
            "finish",
            "结束",
            "结束任务",
            lambda args: ToolResult(
                observation="完成",
                data={"value": args["value"]},
                done=True,
            ),
        ),
    ]
    outcome = AgentRuntime(provider, tools, system="测试 Agent").run(
        goal="容错", state={}, fallback=None
    )

    assert outcome.finished is True
    assert outcome.result["value"] == "after-error"
    assert "工具坏了" in outcome.steps[0].detail


def test_runtime_uses_fallback_when_budget_is_exhausted():
    provider = ScriptedProvider([action("inspect")] * 3)
    inspect = AgentTool(
        "inspect",
        "查看",
        "查看",
        lambda _args: ToolResult(observation="继续"),
    )

    def fallback(state):
        return ToolResult(
            observation="回退完成",
            data={"value": "fallback"},
            done=True,
        )

    outcome = AgentRuntime(provider, [inspect], system="测试 Agent", max_steps=3).run(
        goal="预算", state={}, fallback=fallback
    )

    assert outcome.finished is True
    assert outcome.fallback_used is True
    assert outcome.result["value"] == "fallback"
    assert outcome.steps[-1].label == "改用基础方式"
