"""统一的错误响应形状：客户端只认 `detail` 与 `code`，不用去猜结构。"""

from __future__ import annotations

from typing import Any

from rest_framework.exceptions import ErrorDetail
from rest_framework.views import exception_handler


def _first_message(detail: Any) -> str:
    if isinstance(detail, dict):
        for value in detail.values():
            message = _first_message(value)
            if message:
                return message
        return ""
    if isinstance(detail, (list, tuple)):
        for value in detail:
            message = _first_message(value)
            if message:
                return message
        return ""
    if isinstance(detail, ErrorDetail):
        return str(detail)
    return str(detail) if detail else ""


def api_exception_handler(exc, context):  # type: ignore[no-untyped-def]
    response = exception_handler(exc, context)
    if response is None:
        return None
    detail = response.data.get("detail") if isinstance(response.data, dict) else None
    response.data = {
        "detail": _first_message(detail if detail is not None else response.data),
        "errors": response.data if detail is None else detail,
    }
    return response

