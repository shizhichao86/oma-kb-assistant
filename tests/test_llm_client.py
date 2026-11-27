"""LLMClient 单测：工具 schema 转换、响应解析、complete 结构化输出（mock _post）。"""
from __future__ import annotations

from kb.config import Settings
from kb.llm_client import LLMClient, _parse_anthropic, _parse_openai, to_native_tools

SCHEMAS = [{"name": "read_index", "description": "idx", "input_schema": {"type": "object", "properties": {}, "required": []}}]


def test_to_native_tools_openai():
    out = to_native_tools(SCHEMAS, "openai")
    assert out[0]["type"] == "function"
    assert out[0]["function"]["name"] == "read_index"
    assert out[0]["function"]["parameters"] == SCHEMAS[0]["input_schema"]


def test_to_native_tools_anthropic():
    out = to_native_tools(SCHEMAS, "anthropic")
    assert out[0]["type"] == "custom"
    assert out[0]["name"] == "read_index"
    assert out[0]["input_schema"] == SCHEMAS[0]["input_schema"]


def test_parse_openai_tool_call():
    data = {"choices": [{"finish_reason": "tool_calls", "message": {
        "content": None,
        "tool_calls": [{"id": "tc1", "type": "function", "function": {"name": "read_topic", "arguments": '{"topic_id":"T01"}'}}],
    }}]}
    r = _parse_openai(data)
    assert r["tool_calls"][0]["name"] == "read_topic"
    assert r["tool_calls"][0]["input"] == {"topic_id": "T01"}
    assert r["stop_reason"] == "tool_calls"


def test_parse_anthropic_tool_use():
    data = {"stop_reason": "tool_use", "content": [
        {"type": "text", "text": "查询中"},
        {"type": "tool_use", "id": "tu1", "name": "read_topic", "input": {"topic_id": "T02"}},
    ]}
    r = _parse_anthropic(data)
    assert r["tool_calls"][0]["name"] == "read_topic"
    assert r["tool_calls"][0]["input"] == {"topic_id": "T02"}
    assert r["content_text"] == "查询中"


class _FakeLLM(LLMClient):
    """绕过真实 HTTP，_post 返回预设响应。"""

    def __init__(self, protocol: str, responses):
        self.protocol = protocol
        self.base = "https://fake/v1"
        self.api_key = "fake"
        self.model_role = "builder"
        self.timeout = 10
        self.settings = Settings(llm_base_url="https://fake", llm_api_key="fake", llm_builder_model="m")
        self._responses = responses
        self._n = 0

    def _post(self, path, headers, body):
        r = self._responses[min(self._n, len(self._responses) - 1)]
        self._n += 1
        return r


def test_complete_openai_tool_use():
    schema = {"type": "object", "properties": {"claims": {"type": "array"}}, "required": ["claims"]}
    resp = {"choices": [{"finish_reason": "tool_calls", "message": {
        "content": None,
        "tool_calls": [{"id": "r", "type": "function", "function": {"name": "record_result", "arguments": '{"claims":[]}'}}],
    }}]}
    c = _FakeLLM("openai", [resp])
    out = c.complete(system="s", user="u", schema=schema)
    assert out == {"claims": []}


def test_complete_json_fallback():
    schema = {"type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]}
    # 第一次 tool_use 报错（_post 抛 LLMError），第二次返回纯文本 JSON
    from kb.llm_client import LLMError
    responses = [
        LLMError(400, "no tools"),
        {"choices": [{"finish_reason": "stop", "message": {"content": '```json\n{"x": "v"}\n```'}}]},
    ]

    class C(_FakeLLM):
        def _post(self, path, headers, body):
            r = responses[self._n]
            self._n += 1
            if isinstance(r, LLMError):
                raise r
            return r

    out = C("openai", []).complete(system="s", user="u", schema=schema)
    assert out == {"x": "v"}
