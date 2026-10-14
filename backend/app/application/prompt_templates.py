"""常用提示词模板：存一份、下次勾选。

模板是用户给自己写的小抄，最后要填进工作台的「补充要求」输入框，所以内容上限
直接复用那个输入框的上限（同一个常量），避免存得下、却填不进去。
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.domain.summary_options import MAX_CUSTOM_PROMPT
from app.infrastructure.models import PromptTemplate, utcnow

# 名字是列表里的短标签，太长会把「勾选」那一栏挤变形
MAX_TEMPLATE_NAME = 30


class PromptTemplateError(ValueError):
    """模板内容不合法：名字或内容为空、超出长度上限。"""


def _clean_name(raw: str) -> str:
    name = raw.strip()
    if not name:
        raise PromptTemplateError("常用提示词的名字不能为空")
    if len(name) > MAX_TEMPLATE_NAME:
        raise PromptTemplateError(f"名字最多 {MAX_TEMPLATE_NAME} 个字")
    return name


def _clean_content(raw: str) -> str:
    content = raw.strip()
    if not content:
        raise PromptTemplateError("提示词内容不能为空")
    if len(content) > MAX_CUSTOM_PROMPT:
        raise PromptTemplateError(f"提示词内容最多 {MAX_CUSTOM_PROMPT} 个字")
    return content


def list_templates(session: Session) -> list[PromptTemplate]:
    """常用的排前面：先按最近用过的时间，再按存下来的时间。

    `last_used_at` 为空表示还没用过，排在用过的后面（SQLite 里 False 比 True 小）。
    """

    return list(
        session.scalars(
            select(PromptTemplate).order_by(
                PromptTemplate.last_used_at.is_(None),
                PromptTemplate.last_used_at.desc(),
                PromptTemplate.created_at.desc(),
            )
        )
    )


def get_template(session: Session, template_id: str) -> PromptTemplate | None:
    return session.get(PromptTemplate, template_id)


def save_template(session: Session, name: str, content: str) -> PromptTemplate:
    """存一条模板；重名就算「改内容」，列表里不留重复项。"""

    cleaned_name = _clean_name(name)
    cleaned_content = _clean_content(content)
    existing = session.scalar(
        select(PromptTemplate).where(PromptTemplate.name == cleaned_name)
    )
    if existing is not None:
        existing.content = cleaned_content
        session.commit()
        return existing
    template = PromptTemplate(name=cleaned_name, content=cleaned_content)
    session.add(template)
    session.commit()
    return template


def update_template(
    session: Session,
    template_id: str,
    *,
    name: str | None = None,
    content: str | None = None,
) -> PromptTemplate | None:
    """改名或改内容。传 None 的字段保持不动；模板不存在返回 None。"""

    template = get_template(session, template_id)
    if template is None:
        return None
    if name is not None:
        cleaned_name = _clean_name(name)
        clash = session.scalar(
            select(PromptTemplate).where(
                PromptTemplate.name == cleaned_name, PromptTemplate.id != template_id
            )
        )
        if clash is not None:
            raise PromptTemplateError(f"已经有一条叫「{cleaned_name}」的常用提示词")
        template.name = cleaned_name
    if content is not None:
        template.content = _clean_content(content)
    session.commit()
    return template


def mark_used(session: Session, template_id: str) -> PromptTemplate | None:
    """记一次使用：次数加一、刷新时间戳，列表里就会浮到最上面。"""

    template = get_template(session, template_id)
    if template is None:
        return None
    template.use_count += 1
    template.last_used_at = utcnow()
    session.commit()
    return template


def delete_template(session: Session, template_id: str) -> bool:
    """删掉一条；返回 False 表示本来就没有这条。"""

    template = get_template(session, template_id)
    if template is None:
        return False
    session.delete(template)
    session.commit()
    return True
