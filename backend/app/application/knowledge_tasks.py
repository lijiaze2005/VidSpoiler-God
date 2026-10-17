"""知识询问的后台任务。

前端不等待一次长请求，而是创建任务后轮询；每次模型调用返回时把累计用量写进
任务行，页面上就能看到当前步骤和已经用掉的 token。这里不使用流式响应。
"""

from __future__ import annotations

import json
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.application.knowledge_agent import (
    ask as ask_knowledge,
)
from app.application.knowledge_agent import (
    build_knowledge_base,
    result_payload,
)
from app.application.knowledge_agent import (
    build_provider as build_knowledge_provider,
)
from app.application.token_usage import TokenUsageTracker
from app.config import settings
from app.domain import AccountBlocked
from app.infrastructure import account_api
from app.infrastructure.account_api import AccountApiError
from app.infrastructure.account_store import read_token
from app.infrastructure.database import SessionLocal
from app.infrastructure.models import KnowledgeAskTask


def create_knowledge_task(
    session: Session,
    *,
    question: str,
    summary_ids: list[str],
    links: list[str],
    agent_mode: str = "quick",
) -> KnowledgeAskTask:
    task = KnowledgeAskTask(
        question=question.strip(),
        summary_ids=json.dumps(summary_ids, ensure_ascii=False),
        links=json.dumps(links, ensure_ascii=False),
        agent_mode=agent_mode,
        status="queued",
        progress=0,
        message="等待处理",
    )
    session.add(task)
    session.commit()
    session.refresh(task)
    return task


def start_knowledge_task(task_id: str, workspace: str) -> None:
    """在后台线程里跑一条提问；调用方只拿任务 id 去轮询。"""

    threading.Thread(
        target=run_knowledge_task,
        args=(task_id, workspace),
        name=f"knowledge-{task_id[:8]}",
        daemon=True,
    ).start()


def _account_block_reason() -> str:
    if not settings.account_gate_enabled:
        return ""
    token = read_token()
    if not token:
        return "登录已失效，请重新登录"
    try:
        status = account_api.quota_check(token, 0)
    except AccountApiError as exc:
        return f"无法确认账号状态：{exc}"
    if not status.get("allowed"):
        return str(status.get("reason") or "账号已被停用")
    return ""


def resume_knowledge_tasks(workspace: str) -> None:
    """应用重启后把没跑完的提问重新排队，避免页面一直停在“处理中”。"""

    with SessionLocal(workspace) as session:
        tasks = session.scalars(
            select(KnowledgeAskTask).where(
                KnowledgeAskTask.status.in_(["queued", "running"])
            )
        ).all()
        task_ids = [task.id for task in tasks]
        for task in tasks:
            task.status = "queued"
            task.message = "应用重启，任务重新排队"
        if task_ids:
            session.commit()
    for task_id in task_ids:
        start_knowledge_task(task_id, workspace)


def run_knowledge_task(task_id: str, workspace: str) -> None:
    with SessionLocal(workspace) as session:
        task = session.get(KnowledgeAskTask, task_id)
        if task is None or task.status != "queued":
            return
        reason = _account_block_reason()
        if reason:
            task.status = "failed"
            task.progress = 100
            task.message = "账号已被停用"
            task.error_message = reason[:500]
            session.commit()
            return

        task.status = "running"
        task.progress = 5
        task.message = "正在整理提问素材"
        session.commit()

        summary_ids = json.loads(task.summary_ids or "[]")
        links = json.loads(task.links or "[]")
        deep = task.agent_mode == "deep"
        steps: list[dict[str, str]] = []

        def on_usage(usage: TokenUsageTracker) -> None:
            task.prompt_tokens = usage.prompt_tokens
            task.completion_tokens = usage.completion_tokens
            session.commit()

        def on_step(step) -> None:  # type: ignore[no-untyped-def]
            reason = _account_block_reason()
            if reason:
                raise AccountBlocked(reason)
            steps.append({"label": step.label, "detail": step.detail})
            task.steps_json = json.dumps(steps, ensure_ascii=False)
            task.progress = min(92, 10 + len(steps) * 12)
            task.message = f"{step.label}：{step.detail}"[:500]
            session.commit()

        usage = TokenUsageTracker(on_change=on_usage)
        try:
            knowledge_base, missing = build_knowledge_base(
                session,
                summary_ids,
                links,
                include_visual=deep,
                include_memory=deep,
            )
            if missing:
                preview = "、".join(item[:80] for item in missing[:5])
                raise ValueError(
                    f"这些链接还没有提取文案：{preview}。"
                    "请先在工作台提取，或改用已经生成的总结稿"
                )
            if not knowledge_base.sources or not knowledge_base.chunks:
                raise ValueError("选中的素材里没有可检索的内容")

            result = ask_knowledge(
                build_knowledge_provider(session, usage=usage),
                task.question,
                knowledge_base,
                agent_mode=task.agent_mode,
                on_step=on_step,
            )
            task.result_json = json.dumps(result_payload(result), ensure_ascii=False)
            task.prompt_tokens = max(task.prompt_tokens, result.prompt_tokens)
            task.completion_tokens = max(task.completion_tokens, result.completion_tokens)
            task.status = "done"
            task.progress = 100
            task.message = "回答完成"
        except Exception as exc:  # noqa: BLE001 - 后台任务把失败写回任务行
            task.status = "failed"
            task.progress = 100
            task.message = "提问失败"
            task.error_message = str(exc)[:500]
        finally:
            session.commit()
