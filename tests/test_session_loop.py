"""session_loop 单测：用 FakeOMA 模拟事件流，验证 Custom Tool 闭环逻辑。

不依赖真实凭据；mock 不能替代真实联调，但保证事件处理状态机正确。
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Iterator

from kb.session_loop import run_turn


@dataclass
class FakeSettings:
    oma_max_turns: int = 8
    oma_stream_timeout: int = 600


@dataclass
class FakeOMA:
    events: list[dict[str, Any]]
    settings: FakeSettings = field(default_factory=FakeSettings)
    sent: list[dict[str, Any]] = field(default_factory=list)

    @contextmanager
    def stream_events(self, session_id: str) -> Iterator[Any]:
        yield iter(self.events)

    def send_user_message(self, session_id: str, text: str) -> None:
        self.sent.append({"kind": "user.message", "session": session_id, "text": text})

    def send_custom_tool_result(self, session_id: str, tool_use_id: str, content_text: str) -> None:
        self.sent.append({"kind": "custom_tool_result", "session": session_id, "id": tool_use_id, "text": content_text})


def test_plain_end_turn_no_tools():
    oma = FakeOMA(events=[
        {"type": "agent.message", "id": "m1", "content": [{"type": "text", "text": "收到消息。"}]},
        {"type": "session.status_idle", "id": "s1", "stop_reason": {"type": "end_turn"}},
    ])
    turn = run_turn(oma, session_id="ses_x", user_text="hi", tool_handler=None)
    assert turn.ended_normally
    assert turn.text == "收到消息。"
    assert turn.stop_reason == "end_turn"
    assert turn.tool_calls == []
    assert oma.sent[0]["kind"] == "user.message"


def test_custom_tool_round_trip():
    code = "KBDEMO-abcd1234"
    tool_events: list[dict[str, Any]] = [
        {"type": "agent.custom_tool_use", "id": "tu_1", "name": "read_demo", "input": {}},
        {"type": "session.status_idle", "id": "s1",
         "stop_reason": {"type": "requires_action", "event_ids": ["tu_1"]}},
        {"type": "agent.message", "id": "m1",
         "content": [{"type": "text", "text": f"识别码是 {code}。"}]},
        {"type": "session.status_idle", "id": "s2", "stop_reason": {"type": "end_turn"}},
    ]
    oma = FakeOMA(events=tool_events)

    def handler(name: str, inp: dict[str, Any]) -> str:
        assert name == "read_demo"
        return f"# demo\n识别码：{code}\n"

    turn = run_turn(oma, session_id="ses_t", user_text="读 demo", tool_handler=handler)
    assert turn.ended_normally
    assert code in turn.text
    assert len(turn.tool_calls) == 1
    assert turn.tool_calls[0].name == "read_demo"
    assert turn.tool_calls[0].result is not None
    assert code in turn.tool_calls[0].result
    # 回传了正确 id 的工具结果
    results = [s for s in oma.sent if s["kind"] == "custom_tool_result"]
    assert len(results) == 1
    assert results[0]["id"] == "tu_1"
    assert code in results[0]["text"]


def test_requires_action_without_handler_marks_error():
    oma = FakeOMA(events=[
        {"type": "agent.custom_tool_use", "id": "tu_1", "name": "read_demo", "input": {}},
        {"type": "session.status_idle", "id": "s1",
         "stop_reason": {"type": "requires_action", "event_ids": ["tu_1"]}},
        {"type": "session.status_idle", "id": "s2", "stop_reason": {"type": "end_turn"}},
    ])
    turn = run_turn(oma, session_id="ses_e", user_text="hi", tool_handler=None)
    # 无 handler 时仍回传占位结果避免永久阻塞，且工具调用标记 error
    results = [s for s in oma.sent if s["kind"] == "custom_tool_result"]
    assert len(results) == 1
    assert turn.tool_calls[0].error == "no_tool_handler"


def test_multiple_tools_in_one_requires_action():
    oma = FakeOMA(events=[
        {"type": "agent.custom_tool_use", "id": "tu_1", "name": "read_demo", "input": {}},
        {"type": "agent.custom_tool_use", "id": "tu_2", "name": "read_demo", "input": {}},
        {"type": "session.status_idle", "id": "s1",
         "stop_reason": {"type": "requires_action", "event_ids": ["tu_2", "tu_1"]}},
        {"type": "agent.message", "id": "m1", "content": [{"type": "text", "text": "done"}]},
        {"type": "session.status_idle", "id": "s2", "stop_reason": {"type": "end_turn"}},
    ])

    def handler(name: str, inp: dict[str, Any]) -> str:
        return "ok"

    turn = run_turn(oma, session_id="ses_m", user_text="hi", tool_handler=handler)
    assert turn.ended_normally
    ids = {s["id"] for s in oma.sent if s["kind"] == "custom_tool_result"}
    assert ids == {"tu_1", "tu_2"}


def test_session_error_breaks():
    oma = FakeOMA(events=[
        {"type": "session.error", "id": "e1", "error": {"message": "boom"}},
    ])
    turn = run_turn(oma, session_id="ses_err", user_text="hi", tool_handler=None)
    assert turn.error is not None
    assert "session.error" in turn.error
    assert not turn.ended_normally
