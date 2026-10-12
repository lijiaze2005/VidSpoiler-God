#!/usr/bin/env python
"""Django 命令行入口。"""

from __future__ import annotations

import os
import sys


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:  # pragma: no cover - 环境没装好时的提示
        raise ImportError(
            "没能导入 Django：请先在 server 目录建好虚拟环境并安装依赖"
        ) from exc
    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()

