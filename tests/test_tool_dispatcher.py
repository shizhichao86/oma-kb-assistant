"""tool_dispatcher 单测：白名单、错误隔离、输出截断。"""
from __future__ import annotations

from kb.tool_dispatcher import ToolDispatcher


def _disp_with_demo() -> ToolDispatcher:
    d = ToolDispatcher(max_output_chars=50)
    d.register(
        "read_demo",
        lambda inp: "demo content",
        description="demo",
        input_schema={"type": "object", "properties": {}, "required": []},
    )
    return d


def test_register_and_schemas():
    d = _disp_with_demo()
    schemas = d.schemas()
    assert len(schemas) == 1
    assert schemas[0]["type"] == "custom"
    assert schemas[0]["name"] == "read_demo"
    assert "input_schema" in schemas[0]
    assert d.tool_names() == ["read_demo"]


def test_call_success():
    d = _disp_with_demo()
    out = d("read_demo", {})
    assert out == "demo content"
    assert d.calls[-1]["ok"] is True
    assert d.calls[-1]["output_len"] == len("demo content")


def test_unknown_tool_returns_error_text():
    d = _disp_with_demo()
    out = d("nope", {})
    assert "未注册" in out
    assert d.calls[-1]["ok"] is False
    assert "error" in d.calls[-1]


def test_handler_exception_isolated():
    d = ToolDispatcher()
    d.register("boom", lambda inp: (_ for _ in ()).throw(RuntimeError("x")), description="b", input_schema={"type": "object"})
    out = d("boom", {})
    assert "执行错误" in out
    assert d.calls[-1]["ok"] is False


def test_output_truncation():
    d = ToolDispatcher(max_output_chars=10)
    d.register("big", lambda inp: "x" * 100, description="b", input_schema={"type": "object"})
    out = d("big", {})
    assert len(out) <= 60  # 截断 + 提示
    assert "截断" in out


def test_non_str_return_serialized():
    d = ToolDispatcher()
    d.register("obj", lambda inp: {"k": "v"}, description="b", input_schema={"type": "object"})
    out = d("obj", {})
    assert '"k"' in out and '"v"' in out
