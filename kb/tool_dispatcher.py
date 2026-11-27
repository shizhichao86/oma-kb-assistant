"""自定义工具分发器：白名单、参数校验、输出限制、错误隔离。

T02 注册 read_demo；T05 注册 read_index/read_topic/read_source。
模型不能自行选择文件路径；工具结果经此处分发，错误不当成功。
"""
from __future__ import annotations

import json
import logging
from typing import Any, Callable

log = logging.getLogger("kb.tools")

MAX_OUTPUT_CHARS = 20000


class ToolDispatcher:
    def __init__(self, *, max_output_chars: int = MAX_OUTPUT_CHARS):
        self._handlers: dict[str, Callable[[dict[str, Any]], Any]] = {}
        self._schemas: dict[str, dict[str, Any]] = {}
        self.max_output_chars = max_output_chars
        self.calls: list[dict[str, Any]] = []

    def register(
        self,
        name: str,
        handler: Callable[[dict[str, Any]], Any],
        *,
        description: str,
        input_schema: dict[str, Any],
    ) -> None:
        self._handlers[name] = handler
        self._schemas[name] = {
            "type": "custom",
            "name": name,
            "description": description,
            "input_schema": input_schema,
        }

    def schemas(self) -> list[dict[str, Any]]:
        return list(self._schemas.values())

    def tool_names(self) -> list[str]:
        return list(self._handlers.keys())

    def agent_tools(self) -> list[dict[str, Any]]:
        """供 Agent 创建使用：toolset 框架（内置工具全关）+ 自定义工具。
        OMA 要求带 agent_toolset_20260401 条目才会把 custom 工具呈现给模型（依据 docs/zh/tools.mdx）。"""
        return [
            {"type": "agent_toolset_20260401", "default_config": {"enabled": False}},
            *self.schemas(),
        ]

    def __call__(self, name: str, input: dict[str, Any]) -> str:
        """ToolHandler 接口：供 session_loop.run_turn 调用。"""
        record: dict[str, Any] = {"name": name, "input": input}
        out: Any
        try:
            handler = self._handlers.get(name)
            if handler is None:
                raise ValueError(f"未注册的工具: {name}")
            out = handler(input)
            if not isinstance(out, str):
                out = json.dumps(out, ensure_ascii=False)
            if len(out) > self.max_output_chars:
                out = out[: self.max_output_chars] + f"\n…[已截断，原始 {len(out)} 字符]"
            record["output_len"] = len(out)
            record["ok"] = True
        except Exception as exc:  # noqa: BLE001
            out = f"[工具 {name} 执行错误：{exc}]"
            record["error"] = f"{exc!r}"
            record["ok"] = False
            log.warning("工具 %s 执行失败: %r", name, exc)
        self.calls.append(record)
        return out
