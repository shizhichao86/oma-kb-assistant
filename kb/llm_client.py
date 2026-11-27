"""Local First LLM Client（LF1）：统一 OpenAI / Anthropic 协议，Builder 与 Analyst 共用。

- OpenAI 协议：POST {base}/v1/chat/completions，function calling + JSON 回退。
- Anthropic 协议：POST {base}/v1/messages，tool_use + JSON 回退。
实现 ModelClient Protocol（complete）供 Builder；chat_turn 供 Analyst Agent Loop。
真实 HTTP 经 _post 可替换，便于 mock。
"""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from .config import Settings
from .model_client import _extract_json_from_text as _text_json, _safe_json

log = logging.getLogger("kb.llm")


class LLMError(RuntimeError):
    def __init__(self, status: int, body: str):
        self.status = status
        self.body = body[:600]
        super().__init__(f"LLM {status}: {self.body}")


def _ensure_v1(base: str) -> str:
    b = base.rstrip("/")
    return b if b.endswith("/v1") else b + "/v1"


def to_native_tools(schemas: list[dict[str, Any]], protocol: str) -> list[dict[str, Any]]:
    """把 KnowledgeService 的 anthropic 风格 tool schema 转为目标协议原生格式。"""
    if protocol == "anthropic":
        return [
            {
                "type": "custom",
                "name": s["name"],
                "description": s.get("description", ""),
                "input_schema": s.get("input_schema", {"type": "object"}),
            }
            for s in schemas
        ]
    # openai function 格式
    return [
        {
            "type": "function",
            "function": {
                "name": s["name"],
                "description": s.get("description", ""),
                "parameters": s.get("input_schema", {"type": "object"}),
            },
        }
        for s in schemas
    ]


class LLMClient:
    def __init__(self, settings: Settings | None = None, *, model_role: str = "builder"):
        self.settings = settings or _default_settings()
        s = self.settings
        if not s.has_llm():
            raise LLMError(0, "缺少 LLM_BASE_URL/LLM_API_KEY 或模型，请在 .env 填写 LLM_*")
        self.protocol = s.llm_protocol.lower()
        self.base = _ensure_v1(s.llm_base_url)
        self.api_key = s.llm_api_key
        self.model_role = model_role
        self.timeout = s.llm_request_timeout
        self._http = httpx.Client(timeout=self.timeout)

    @property
    def model(self) -> str:
        return self.settings.llm_model_for(self.model_role)

    # ---- HTTP seam（可 mock）----
    def _post(self, path: str, headers: dict[str, str], body: dict[str, Any]) -> dict[str, Any]:
        url = self.base + path
        try:
            resp = self._http.post(url, headers=headers, json=body)
        except httpx.HTTPError as exc:
            raise LLMError(0, f"transport: {exc!r}") from exc
        if resp.status_code >= 400:
            raise LLMError(resp.status_code, resp.text)
        return resp.json()

    def _headers(self) -> dict[str, str]:
        if self.protocol == "anthropic":
            return {
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            }
        return {
            "Authorization": f"Bearer {self.api_key}",
            "content-type": "application/json",
        }

    # ---- 低层：一轮 chat（带工具）----
    def chat_turn(
        self,
        *,
        messages: list[dict[str, Any]],
        system: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        model: str | None = None,
        max_tokens: int = 2048,
        temperature: float | None = None,
        frequency_penalty: float | None = None,
    ) -> dict[str, Any]:
        """返回归一化结果：{content_text, tool_calls:[{id,name,input}], stop_reason}。"""
        native_tools = to_native_tools(tools, self.protocol) if tools else None
        if self.protocol == "anthropic":
            body: dict[str, Any] = {
                "model": model or self.model,
                "max_tokens": max_tokens,
                "messages": _to_anthropic_messages(messages),
            }
            if system:
                body["system"] = system
            if native_tools:
                body["tools"] = native_tools
                body["tool_choice"] = tool_choice or {"type": "auto"}
            if temperature is not None:
                body["temperature"] = temperature
            data = self._post("/messages", self._headers(), body)
            return _parse_anthropic(data)
        # openai
        body = {
            "model": model or self.model,
            "max_tokens": max_tokens,
            "messages": _to_openai_messages(messages, system),
        }
        if native_tools:
            body["tools"] = native_tools
            body["tool_choice"] = tool_choice or "auto"
        if temperature is not None:
            body["temperature"] = temperature
        if frequency_penalty is not None:
            body["frequency_penalty"] = frequency_penalty
        data = self._post("/chat/completions", self._headers(), body)
        return _parse_openai(data)

    # ---- 低层：流式 chat（生成器，逐 token yield，供 st.write_stream / CLI 流式）----
    def stream_chat(
        self,
        *,
        messages: list[dict[str, Any]],
        system: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: Any = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float | None = None,
        frequency_penalty: float | None = None,
        out: dict[str, Any] | None = None,
    ):
        """生成器：yield 文本片段；结束后把 {content_text, tool_calls, stop_reason} 写入 out。
        openai 协议用 stream:true SSE；anthropic 协议回退非流式（一次性 yield 全文）。"""
        import json as _json
        out = out if out is not None else {}
        if self.protocol != "openai":
            res = self.chat_turn(messages=messages, system=system, tools=tools, tool_choice=tool_choice,
                                 model=model, max_tokens=max_tokens, temperature=temperature)
            if res.get("content_text"):
                yield res["content_text"]
            out.update(res)
            return
        native_tools = to_native_tools(tools, self.protocol) if tools else None
        body: dict[str, Any] = {
            "model": model or self.model,
            "max_tokens": max_tokens,
            "messages": _to_openai_messages(messages, system),
            "stream": True,
        }
        if native_tools:
            body["tools"] = native_tools
            body["tool_choice"] = tool_choice or "auto"
        if temperature is not None:
            body["temperature"] = temperature
        if frequency_penalty is not None:
            body["frequency_penalty"] = frequency_penalty
        text_parts: list[str] = []
        tool_acc: dict[int, dict[str, Any]] = {}
        stop_reason = None
        url = self.base + "/chat/completions"
        try:
            with self._http.stream("POST", url, headers=self._headers(), json=body, timeout=self.timeout) as resp:
                if resp.status_code >= 400:
                    raise LLMError(resp.status_code, resp.read().decode("utf-8", "ignore"))
                for line in resp.iter_lines():
                    if not line or not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        chunk = _json.loads(payload)
                    except Exception:  # noqa: BLE001
                        continue
                    choice = (chunk.get("choices") or [{}])[0]
                    delta = choice.get("delta") or {}
                    piece = delta.get("content")  # 只流可见 content，忽略 reasoning_content
                    if piece:
                        text_parts.append(piece)
                        yield piece
                    for tc in delta.get("tool_calls") or []:
                        idx = tc.get("index", 0)
                        acc = tool_acc.setdefault(idx, {"id": tc.get("id", ""), "name": "", "arguments": ""})
                        if tc.get("id"):
                            acc["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            acc["name"] = fn["name"]
                        if fn.get("arguments"):
                            acc["arguments"] += fn["arguments"]
                    if choice.get("finish_reason"):
                        stop_reason = choice["finish_reason"]
        except httpx.HTTPError as exc:
            raise LLMError(0, f"transport: {exc!r}") from exc
        tool_calls = []
        for idx in sorted(tool_acc):
            acc = tool_acc[idx]
            tool_calls.append({"id": acc["id"], "name": acc["name"], "input": _safe_json(acc["arguments"]) or {}})
        out.update({"content_text": "".join(text_parts), "tool_calls": tool_calls, "stop_reason": stop_reason})

    # ---- Builder：结构化输出（实现 ModelClient Protocol）----
    def complete(self, *, system: str, user: str, schema: dict[str, Any], max_tokens: int = 8192) -> dict[str, Any]:
        tool_name = "record_result"
        tool_schema = [{"name": tool_name, "description": "Record the structured result.", "input_schema": schema}]
        if self.protocol == "anthropic":
            forced = {"type": "tool", "name": tool_name}
            auto = {"type": "auto"}
        else:
            forced = {"type": "function", "function": {"name": tool_name}}
            auto = "auto"

        def _extract(res):
            if not res:
                return None
            if res.get("tool_calls"):
                inp = res["tool_calls"][0]["input"]
                if isinstance(inp, dict):
                    return inp
                if isinstance(inp, str):
                    return _safe_json(inp) or {}
            return _safe_json(res.get("content_text", "")) or _first_json(res.get("content_text", ""))

        # 1) forced tool_choice —— 改用流式绕开网关 15 秒非流式超时
        try:
            so: dict[str, Any] = {}
            list(self.stream_chat(
                messages=[{"role": "user", "content": user}],
                system=system, tools=tool_schema, tool_choice=forced,
                max_tokens=max_tokens, temperature=0.1, out=so,
            ))
            out = _extract(so)
            if out is not None:
                return out
        except LLMError as exc:
            log.info("forced tool_choice 不支持(%s)，改用 auto", str(exc)[:80])
        # 2) auto tool_choice（flash 等）；流式
        try:
            so2: dict[str, Any] = {}
            list(self.stream_chat(
                messages=[{"role": "user", "content": user + "\n\n（请通过 record_result 工具输出结构化结果）"}],
                system=system, tools=tool_schema, tool_choice=auto,
                max_tokens=max_tokens, temperature=0.1, out=so2,
            ))
            out = _extract(so2)
            if out is not None:
                return out
        except LLMError as exc:
            log.warning("auto tool_use 失败，回退 JSON-in-text: %s", str(exc)[:80])
        # 3) 最后兜底：纯文本 JSON（流式）
        so3: dict[str, Any] = {}
        list(self.stream_chat(
            messages=[{"role": "user", "content": system + "\n\nSchema:\n" + json.dumps(schema, ensure_ascii=False) + "\n\n" + user + "\n\n严格只输出符合 schema 的 JSON。"}],
            max_tokens=max_tokens, temperature=0.1, out=so3,
        ))
        return _safe_json(so3.get("content_text", "")) or _first_json(so3.get("content_text", "")) or {}

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _first_json(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    import re
    m = re.search(r"\{[\s\S]*\}", text)
    return _safe_json(m.group(0)) if m else None


# ---- 消息格式转换 ----
def _to_openai_messages(messages: list[dict[str, Any]], system: str | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if system:
        out.append({"role": "system", "content": system})
    for m in messages:
        role = m.get("role", "user")
        if m.get("tool_calls"):
            tcs = [
                {"id": tc.get("id", ""), "type": "function",
                 "function": {"name": tc.get("name", ""), "arguments": json.dumps(tc.get("input", {}), ensure_ascii=False)}}
                for tc in m["tool_calls"]
            ]
            out.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": tcs})
        elif role == "tool":
            out.append({"role": "tool", "tool_call_id": m.get("tool_call_id", ""), "content": m.get("content", "")})
        else:
            out.append({"role": role, "content": m.get("content", "")})
    return out


def _to_anthropic_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role", "user")
        if role == "tool":
            out.append({"role": "user", "content": [{"type": "tool_result", "tool_use_id": m.get("tool_call_id", ""), "content": m.get("content", "")}]})
        elif m.get("tool_calls"):
            content = []
            if m.get("content"):
                content.append({"type": "text", "text": m["content"]})
            for tc in m["tool_calls"]:
                content.append({"type": "tool_use", "id": tc["id"], "name": tc["name"], "input": tc.get("input", {})})
            out.append({"role": "assistant", "content": content})
        else:
            out.append({"role": role if role in ("user", "assistant") else "user", "content": [{"type": "text", "text": m.get("content", "")}]})
    return out


def _parse_openai(data: dict[str, Any]) -> dict[str, Any]:
    msg = (data.get("choices") or [{}])[0].get("message", {})
    tool_calls = []
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function", {})
        tool_calls.append({"id": tc.get("id", ""), "name": fn.get("name", ""), "input": _safe_json(fn.get("arguments", "")) or {}})
    return {
        "content_text": msg.get("content") or "",
        "tool_calls": tool_calls,
        "stop_reason": (data.get("choices") or [{}])[0].get("finish_reason"),
    }


def _parse_anthropic(data: dict[str, Any]) -> dict[str, Any]:
    text_parts: list[str] = []
    tool_calls = []
    for b in data.get("content") or []:
        if b.get("type") == "text":
            text_parts.append(b.get("text", ""))
        elif b.get("type") == "tool_use":
            tool_calls.append({"id": b.get("id", ""), "name": b.get("name", ""), "input": b.get("input", {})})
    return {"content_text": "".join(text_parts), "tool_calls": tool_calls, "stop_reason": data.get("stop_reason")}


def _default_settings() -> Settings:
    from .config import get_settings
    return get_settings()
