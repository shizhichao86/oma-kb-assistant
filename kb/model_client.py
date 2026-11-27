"""可配置 ModelClient：封装 OMA 离线 Messages API，供知识编译使用。

优先用 tool_use + tool_choice 取结构化输出；模型不支持工具时回退到
JSON-in-text 解析。依赖注入：编译器接收 ModelClient，便于 mock 测试。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Protocol

from .oma_client import OMAError, OMAClient

log = logging.getLogger("kb.model")


class ModelClient(Protocol):
    def complete(self, *, system: str, user: str, schema: dict[str, Any], max_tokens: int = 4096) -> dict[str, Any]:
        """返回按 schema 解析出的 JSON 对象。"""
        ...


_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")


class OmaModelClient:
    """真实实现：经 OMA Messages API 调用模型。"""

    def __init__(self, oma: OMAClient, model: str | None = None):
        self.oma = oma
        self.model = model or oma.settings.oma_compiler_model_id

    def complete(self, *, system: str, user: str, schema: dict[str, Any], max_tokens: int = 4096) -> dict[str, Any]:
        tool_name = "record_result"
        tools = [{
            "type": "custom",
            "name": tool_name,
            "description": "Record the structured result for this step.",
            "input_schema": schema,
        }]
        try:
            resp = self.oma.messages_create(
                model=self.model,
                system=system,
                messages=[{"role": "user", "content": user}],
                max_tokens=max_tokens,
                tools=tools,
                tool_choice={"type": "tool", "name": tool_name},
            )
            data = _extract_tool_input(resp, tool_name)
            if data is not None:
                return data
            # 模型未调用工具：尝试从文本解析 JSON
            return _extract_json_from_text(resp)
        except OMAError as exc:
            # 工具不被支持等：回退到纯文本 + JSON 解析
            log.warning("tool_use 失败，回退 JSON-in-text: %s", exc)
            resp = self.oma.messages_create(
                model=self.model,
                system=system + "\n严格只输出符合 schema 的 JSON，不要多余文本。",
                messages=[{"role": "user", "content": user + "\n\nSchema: " + json.dumps(schema, ensure_ascii=False)}],
                max_tokens=max_tokens,
            )
            return _extract_json_from_text(resp)


def _extract_tool_input(resp: dict[str, Any], tool_name: str) -> dict[str, Any] | None:
    for block in resp.get("content", []):
        if isinstance(block, dict) and block.get("type") == "tool_use" and block.get("name") == tool_name:
            inp = block.get("input")
            if isinstance(inp, dict):
                return inp
            if isinstance(inp, str):
                return _safe_json(inp)
    return None


def _extract_json_from_text(resp: dict[str, Any]) -> dict[str, Any]:
    for block in resp.get("content", []):
        if isinstance(block, dict) and block.get("type") == "text":
            m = _JSON_BLOCK_RE.search(block.get("text", ""))
            if m:
                parsed = _safe_json(m.group(0))
                if parsed:
                    return parsed
    log.warning("未能从模型响应解析 JSON，返回空对象")
    return {}


def _safe_json(s: str) -> dict[str, Any] | None:
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else None
    except Exception:  # noqa: BLE001
        pass
    # LLM 输出常见问题：未转义引号、尾逗号等，用 json-repair 兜底
    try:
        import json_repair
        v = json_repair.repair_json(s, return_objects=True)
        return v if isinstance(v, dict) else None
    except Exception:  # noqa: BLE001
        return None
