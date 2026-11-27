"""Brain-mode ModelClient：经托管 Agent（brain mode）调用 LLM。

当 /v1/messages 对 chat_completions 后端模型不可用时，唯一能跑 LLM 的通道是
brain-mode 托管 Agent。本类用一个零工具的「编译 Agent」收发文本，按 schema
输出 JSON，供 kb/compiler 的 Extract/Analyze/Organize 复用。
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any

from .model_client import _safe_json
from .oma_client import OMAClient
from .provision import ensure_agent, ensure_environment, resolve_agent_id_version, resolve_environment_id
from .session_loop import run_turn
from .config import Settings

log = logging.getLogger("kb.brain_model")

COMPILER_SYSTEM = (
    "你是产品知识库的离线编译器。你会收到「阶段指令」「输出 schema」「任务输入」三部分。"
    "请严格按 schema 输出一个 JSON 对象，不要输出任何其他内容：不要 Markdown 围栏、不要解释、不要前后缀。"
    "只使用任务输入中提供的信息，不编造证据 ID 或 claim ID。"
)

_COMPILER_NAME = "kb-compiler"
_JSON_BLOCK_RE = re.compile(r"\{[\s\S]*\}")


class BrainModelClient:
    """经 brain-mode 托管 Agent 完成「结构化输出」调用。"""

    def __init__(self, oma: OMAClient, settings: Settings | None = None):
        self.oma = oma
        self.settings = settings or oma.settings
        self._agent_id: str | None = None
        self._agent_version: int | None = None
        self._env_id: str | None = None
        self._n = 0

    def _ensure(self) -> None:
        if self._agent_id is not None:
            return
        env = ensure_environment(self.oma, self.settings)
        self._env_id = resolve_environment_id(env)
        agent = ensure_agent(
            self.oma, self.settings,
            name=_COMPILER_NAME,
            system=COMPILER_SYSTEM,
            tools=[],  # 零工具：brain mode 不会注入 skill，模型只输出 JSON
            description="OMA KB Assistant 离线知识编译器（brain mode）",
        )
        self._agent_id, self._agent_version = resolve_agent_id_version(agent)
        log.info("compiler agent ready id=%s version=%s", self._agent_id, self._agent_version)

    def complete(self, *, system: str, user: str, schema: dict[str, Any], max_tokens: int = 4096) -> dict[str, Any]:
        self._ensure()
        assert self._agent_id and self._env_id
        sess = self.oma.create_session(
            agent_id=self._agent_id, environment_id=self._env_id,
            agent_version=self._agent_version, title=f"compile-{self._n}",
            metadata={"stage": "compile"},
        )
        self._n += 1
        sid = sess.get("id") or sess.get("session_id")
        full = (
            f"[阶段指令]\n{system}\n\n"
            f"[输出 schema]\n{json.dumps(schema, ensure_ascii=False)}\n\n"
            f"[任务输入]\n{user}\n\n"
            "请严格按 schema 输出 JSON 对象，不要输出任何其他内容。"
        )
        turn = run_turn(self.oma, session_id=sid, user_text=full, tool_handler=None)
        if turn.error and not turn.text:
            log.warning("complete 失败 sid=%s err=%s", sid, turn.error)
            return {}
        data = _extract_first_json(turn.text)
        if not data:
            log.warning("未能从编译 Agent 响应解析 JSON sid=%s text=%s", sid, (turn.text or "")[:200])
        return data or {}


def _extract_first_json(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    # 优先匹配 ```json ... ``` 围栏
    fence = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", text)
    if fence:
        d = _safe_json(fence.group(1))
        if d:
            return d
    m = _JSON_BLOCK_RE.search(text)
    if m:
        return _safe_json(m.group(0))
    return None
