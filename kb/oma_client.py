"""OMA 适配层：封装 Managed Agent 资源与事件流。

设计取舍：
- 资源 CRUD（agents/environments/sessions）用 httpx 直接调用，精确控制
  `?beta=true` 与请求头，便于联调与排错；
- 事件流（sessions.events.send/stream）与离线 Messages 用官方 anthropic SDK，
  复用其 SSE 解析与类型。

云端只接收工具返回的文本，不访问本地文件。凭据不打印。
"""
from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Generator, Iterator

import httpx

try:
    import anthropic
except ImportError as exc:  # pragma: no cover
    raise RuntimeError("需要安装 anthropic SDK：uv pip install anthropic") from exc

from .config import Settings

log = logging.getLogger("kb.oma")

BETA_HEADER = "managed-agents-2026-04-01"


class OMAError(RuntimeError):
    """OMA API 调用失败。body 已做长度截断，不含完整密钥。"""

    def __init__(self, status: int, path: str, body: str, *, request_id: str | None = None):
        self.status = status
        self.path = path
        self.request_id = request_id
        self.body = body[:800]
        super().__init__(f"OMA {status} {path} req_id={request_id}: {self.body}")


def _event_to_dict(ev: Any) -> dict[str, Any]:
    if hasattr(ev, "model_dump"):
        return ev.model_dump()
    if isinstance(ev, dict):
        return ev
    return {"type": getattr(ev, "type", "unknown"), "raw": repr(ev)[:200]}


class OMAClient:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or _default_settings()
        s = self.settings
        if not s.has_credentials():
            raise OMAError(0, "(config)", "缺少 OMA_BASE_URL 或 OMA_API_KEY，请在 .env 中填写")
        self._sdk = anthropic.Anthropic(
            api_key=s.oma_api_key,
            base_url=s.oma_base_url,
            timeout=s.oma_request_timeout,
        )
        self._http = httpx.Client(
            timeout=s.oma_request_timeout,
            headers={
                "X-Api-Key": s.oma_api_key,
                "anthropic-version": s.anthropic_version,
                "anthropic-beta": s.beta_header,
                "content-type": "application/json",
            },
        )
        log.info("OMAClient ready base=%s model=%s", s.oma_base_url, s.oma_model_id or "<unset>")

    # ---- 通用 HTTP ----
    def _url(self, path: str) -> str:
        return f"{self.settings.oma_base_url.rstrip('/')}{path}"

    def _request(self, method: str, path: str, *, params: dict | None = None, body: dict | None = None) -> Any:
        url = self._url(path)
        try:
            resp = self._http.request(method, url, params=params, json=body)
        except httpx.HTTPError as exc:
            raise OMAError(0, path, f"transport: {exc!r}") from exc
        request_id = resp.headers.get("request-id")
        if resp.status_code >= 400:
            raise OMAError(resp.status_code, path, resp.text, request_id=request_id)
        if not resp.content:
            return None
        return resp.json()

    # ---- 模型 ----
    def list_models(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/v1/models")
        return list(data.get("data", []))

    def resolve_model(self, model_id: str) -> str:
        """若 model_id 不在 /v1/models 中，尝试匹配 provider 前缀形式（如 oma/kimi-k2.5）。
        多个匹配取第一个并告警；无匹配原样返回让后续报错。"""
        ids = [m.get("id") for m in self.list_models()]
        if model_id in ids:
            return model_id
        suffix = "/" + model_id
        matches = [i for i in ids if i and i.endswith(suffix)]
        if matches:
            if len(matches) > 1:
                log.warning("model %s 匹配到多个 provider: %s，取 %s", model_id, matches, matches[0])
            return matches[0]
        return model_id

    # ---- 智能体 ----
    def list_agents(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/v1/agents", params={"beta": "true"})
        return list(data.get("data", []))

    def find_agent_by_name(self, name: str) -> dict[str, Any] | None:
        for a in self.list_agents():
            if a.get("name") == name:
                return a
        return None

    def create_agent(
        self,
        *,
        name: str,
        model: str,
        system: str | None = None,
        description: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        metadata: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "name": name,
            "model": {"id": model, "speed": "standard"},
            "tools": tools or [],
            "mcp_servers": [],
            "skills": [],
            "multiagent": None,
        }
        if system is not None:
            body["system"] = system
        if description is not None:
            body["description"] = description
        if metadata:
            body["metadata"] = metadata
        return self._request("POST", "/v1/agents", params={"beta": "true"}, body=body)

    # ---- 环境 ----
    def list_environments(self) -> list[dict[str, Any]]:
        data = self._request("GET", "/v1/environments", params={"beta": "true"})
        return list(data.get("data", []))

    def find_environment_by_name(self, name: str) -> dict[str, Any] | None:
        for e in self.list_environments():
            if e.get("name") == name:
                return e
        return None

    def create_environment(self, *, name: str, description: str | None = None) -> dict[str, Any]:
        body = {
            "name": name,
            "description": description or "OMA KB Assistant runtime",
            "scope": "organization",
            "config": {"type": "cloud"},
            "metadata": {"created_by": "oma-kb-assistant"},
        }
        return self._request("POST", "/v1/environments", params={"beta": "true"}, body=body)

    # ---- 会话 ----
    def create_session(
        self,
        *,
        agent_id: str,
        environment_id: str,
        agent_version: int | None = None,
        title: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        if agent_version is not None:
            agent = {"type": "agent", "id": agent_id, "version": agent_version}
        else:
            agent = agent_id
        body = {
            "agent": agent,
            "environment_id": environment_id,
            "resources": [],
            "vault_ids": [],
            "metadata": metadata or {},
        }
        if title:
            body["title"] = title
        return self._request("POST", "/v1/sessions", params={"beta": "true"}, body=body)

    def retrieve_session(self, session_id: str) -> dict[str, Any]:
        return self._request("GET", f"/v1/sessions/{session_id}", params={"beta": "true"})

    def list_events(self, session_id: str, *, types: list[str] | None = None) -> list[dict[str, Any]]:
        resp = self._sdk.beta.sessions.events.list(session_id, types=types) if types else self._sdk.beta.sessions.events.list(session_id)
        out = []
        for ev in getattr(resp, "data", []) or []:
            out.append(_event_to_dict(ev))
        return out

    # ---- 事件发送（SDK）----
    def send_events(self, session_id: str, events: list[dict[str, Any]]) -> Any:
        return self._sdk.beta.sessions.events.send(session_id, events=events)

    def send_user_message(self, session_id: str, text: str) -> Any:
        return self.send_events(
            session_id,
            [{"type": "user.message", "content": [{"type": "text", "text": text}]}],
        )

    def send_custom_tool_result(self, session_id: str, tool_use_id: str, content_text: str) -> Any:
        return self.send_events(
            session_id,
            [
                {
                    "type": "user.custom_tool_result",
                    "custom_tool_use_id": tool_use_id,
                    "content": [{"type": "text", "text": content_text}],
                }
            ],
        )

    def send_system_message(self, session_id: str, text: str) -> Any:
        return self.send_events(
            session_id,
            [{"type": "system.message", "content": [{"type": "text", "text": text}]}],
        )

    # ---- 事件流（SDK SSE）----
    @contextmanager
    def stream_events(self, session_id: str) -> Generator[Iterator[dict[str, Any]], None, None]:
        """打开会话事件流；先打开流，再发送 user.message，避免竞态。

        由调用方在 with 块内 send，然后迭代 yielded 事件 dict。
        """
        stream = self._sdk.beta.sessions.events.stream(session_id)
        try:
            yield (_event_to_dict(ev) for ev in stream)
        finally:
            try:
                stream.close()
            except Exception:  # pragma: no cover
                pass

    # ---- 离线 Messages API（知识编译用）----
    def messages_create(
        self,
        *,
        model: str | None = None,
        messages: list[dict[str, Any]],
        system: str | None = None,
        max_tokens: int = 4096,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: dict[str, Any] | None = None,
        temperature: float | None = None,
    ) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "model": model or self.settings.oma_model_id,
            "max_tokens": max_tokens,
            "messages": messages,
        }
        if system is not None:
            kwargs["system"] = system
        if tools is not None:
            kwargs["tools"] = tools
        if tool_choice is not None:
            kwargs["tool_choice"] = tool_choice
        if temperature is not None:
            kwargs["temperature"] = temperature
        msg = self._sdk.messages.create(**kwargs)
        return msg.model_dump()

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _default_settings() -> Settings:
    from .config import get_settings
    return get_settings()
