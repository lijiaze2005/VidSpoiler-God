"""AI 总结用的模型服务商。

一个服务商规格 = 一组「接口地址 + 默认模型 + 申请 Key 的页面」。
界面拿它渲染下拉：选中谁，地址和模型名就自动跟着变，用户不用手输。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    id: str
    label: str
    # 预设的接口地址；自定义服务商留空，由用户自己填
    base_url: str
    # 预设的模型名；同样允许用户改，或从 GET /models 的结果里挑
    model: str
    # 申请 Key 的官方页面；自定义服务商没有
    key_url: str | None = None
    # 一句提示，解释这一家有什么要注意的
    hint: str = ""
