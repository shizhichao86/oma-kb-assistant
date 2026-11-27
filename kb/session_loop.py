"""会话单轮驱动：打开流 → 发送消息 → 消费事件 → 工具往返 → 结束。

OMA Custom Tool 闭环（依据 docs/zh/events-and-streaming.mdx）：
1. agent.custom_tool_use 携带 name + input；
2. session.status_idle.stop_reason = requires_action，event_ids 列出待处理工具；
3. 本地执行工具，回传 user.custom_tool_result（按 custom_tool_use_id）；
4. 会话恢复 running，继续消费，直到 stop_reason = end_turn。

单 Session 不并发发消息；设置轮次上限，错误不当成功。
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .oma_client import OMAError, OMAClient

log = logging.getLogger("kb.loop")

ToolHandler = Callable[[str, dict[str, Any]], str]
# (tool_name, input) -> 结果文本


class ToolTimeout(Exception):
    pass


@dataclass
class ToolCall:
    tool_use_id: str
    name: str
    input: dict[str, Any]
    result: str | None = None
    error: str | None = None


@dataclass
class TurnResult:
    session_id: str
    text: str = ""
    stop_reason: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    trace: list[dict[str, Any]] = field(default_factory=list)
    usage: dict[str, Any] | None = None
    error: str | None = None
    elapsed: float = 0.0
    ended_normally: bool = False

    @property
    def answered(self) -> bool:
        return self.ended_normally and bool(self.text) and not self.error


def _stop_reason_dict(ev: dict[str, Any]) -> dict[str, Any] | None:
    sr = ev.get("stop_reason")
    if sr is None:
        return None
    if isinstance(sr, dict):
        return sr
    # SDK 偶尔把 union 序列化为 {"type": ..., ...}；字符串则包装
    if isinstance(sr, str):
        return {"type": sr}
    return {"type": str(sr)}


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    parts: list[str] = []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                parts.append(block.get("text", ""))
            elif isinstance(block, dict) and "text" in block:
                parts.append(block["text"])
    return "".join(parts)


def run_turn(
    oma: OMAClient,
    *,
    session_id: str,
    user_text: str,
    tool_handler: ToolHandler | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    max_turns: int | None = None,
    stream_timeout: float | None = None,
) -> TurnResult:
    """发送一轮用户消息并驱动到结束。返回 TurnResult。

    tool_handler 为 None 时遇到 requires_action 视为错误（不应出现）。
    """
    max_turns = max_turns or oma.settings.oma_max_turns
    deadline = time.monotonic() + (stream_timeout or oma.settings.oma_stream_timeout)
    result = TurnResult(session_id=session_id)
    pending: dict[str, ToolCall] = {}
    t0 = time.monotonic()

    try:
        with oma.stream_events(session_id) as events:
            oma.send_user_message(session_id, user_text)
            result.trace.append({"type": "user.message", "text_len": len(user_text)})

            action_rounds = 0
            for ev in events:
                if time.monotonic() > deadline:
                    result.error = "stream_timeout"
                    raise ToolTimeout("事件流超过时间上限")
                etype = ev.get("type", "unknown")
                evid = ev.get("id")
                if on_event:
                    try:
                        on_event(ev)
                    except Exception as exc:  # noqa: BLE001 — 诊断回调不应中断主循环
                        log.warning("on_event 回调异常: %r", exc)
                result.trace.append({"type": etype, "id": evid})

                if etype == "agent.message":
                    result.text += _text_of(ev.get("content"))
                elif etype == "agent.custom_tool_use":
                    call = ToolCall(
                        tool_use_id=evid or "",
                        name=ev.get("name", ""),
                        input=ev.get("input") or {},
                    )
                    pending[call.tool_use_id] = call
                    result.tool_calls.append(call)
                elif etype == "session.usage":
                    result.usage = ev.get("usage")
                elif etype == "session.status_idle":
                    sr = _stop_reason_dict(ev) or {}
                    srt = sr.get("type")
                    result.stop_reason = srt
                    if srt == "end_turn":
                        result.ended_normally = True
                        break
                    if srt == "budget_reached":
                        result.ended_normally = True
                        result.error = "budget_reached"
                        break
                    if srt == "requires_action":
                        action_rounds += 1
                        if action_rounds > max_turns:
                            result.error = f"max_turns_exceeded({max_turns})"
                            break
                        event_ids = sr.get("event_ids") or []
                        if not event_ids:
                            result.error = "requires_action_without_event_ids"
                            break
                        for eid in event_ids:
                            call = pending.get(eid)
                            if call is None:
                                # 历史中查找（少见）：列出事件补全
                                result.error = f"unknown_tool_use_id:{eid}"
                                break
                            _execute_and_return(oma, session_id, call, tool_handler)
                        if result.error:
                            break
                        # 回传后会话恢复，继续消费流
                        continue
                    # 其他 stop_reason：记录但不中断
                    log.warning("未知 stop_reason=%s ev=%s", srt, evid)
                elif etype == "session.error":
                    err = ev.get("error") or {}
                    result.error = f"session.error:{err.get('message') or err}"
                    break
    except ToolTimeout:
        pass
    except OMAError as exc:
        result.error = f"oma_error:{exc}"
    except Exception as exc:  # noqa: BLE001
        result.error = f"exception:{exc!r}"
    finally:
        result.elapsed = round(time.monotonic() - t0, 2)

    if not result.text and not result.error:
        result.error = result.error or "no_answer"
    return result


def _execute_and_return(
    oma: OMAClient,
    session_id: str,
    call: ToolCall,
    tool_handler: ToolHandler | None,
) -> None:
    if tool_handler is None:
        call.error = "no_tool_handler"
        # 仍回传一个错误结果，避免会话永久阻塞
        oma.send_custom_tool_result(session_id, call.tool_use_id, "[错误：本地未注册该工具]")
        return
    try:
        call.result = tool_handler(call.name, call.input)
    except Exception as exc:  # noqa: BLE001
        call.error = f"{exc!r}"
        call.result = f"[工具执行错误：{exc}]"
    oma.send_custom_tool_result(session_id, call.tool_use_id, call.result or "")
