"""常用提示词接口：列表、保存、改名改内容、删除、记一次使用。

模板只存在本机（和文案库同一套 SQLite），不涉及云端同步。
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.application.prompt_templates import (
    PromptTemplateError,
    delete_template,
    list_templates,
    mark_used,
    save_template,
    update_template,
)
from app.infrastructure.database import get_session
from app.infrastructure.models import PromptTemplate
from app.schemas import PromptTemplatePatch, PromptTemplateRead, PromptTemplateWrite

router = APIRouter(prefix="/api/prompt-templates", tags=["prompt-templates"])

SessionDep = Annotated[Session, Depends(get_session)]

MISSING = "没有这条常用提示词"


@router.get("", response_model=list[PromptTemplateRead])
def list_prompt_templates(session: SessionDep) -> list[PromptTemplate]:
    return list_templates(session)


@router.post("", response_model=PromptTemplateRead)
def save_prompt_template(
    payload: PromptTemplateWrite, session: SessionDep
) -> PromptTemplate:
    try:
        return save_template(session, payload.name, payload.content)
    except PromptTemplateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/{template_id}/use", response_model=PromptTemplateRead)
def use_prompt_template(template_id: str, session: SessionDep) -> PromptTemplate:
    template = mark_used(session, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail=MISSING)
    return template


@router.patch("/{template_id}", response_model=PromptTemplateRead)
def patch_prompt_template(
    template_id: str, payload: PromptTemplatePatch, session: SessionDep
) -> PromptTemplate:
    try:
        template = update_template(
            session, template_id, name=payload.name, content=payload.content
        )
    except PromptTemplateError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if template is None:
        raise HTTPException(status_code=404, detail=MISSING)
    return template


@router.delete("/{template_id}")
def delete_prompt_template(template_id: str, session: SessionDep) -> dict[str, object]:
    if not delete_template(session, template_id):
        raise HTTPException(status_code=404, detail=MISSING)
    return {"id": template_id, "removed": True}
