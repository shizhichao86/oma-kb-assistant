"""资源供给：按名称复用或创建专用 Environment / Agent。

只操作本工具命名（OMA_ENVIRONMENT_NAME / OMA_AGENT_NAME 等）的资源，
不修改共享配置或他人资源。优先复用，记录实际 ID 与版本。
"""
from __future__ import annotations

import logging
from typing import Any

from .config import Settings
from .oma_client import OMAError, OMAClient

log = logging.getLogger("kb.provision")


def resolve_model(oma: OMAClient, settings: Settings) -> str:
    """把 settings.oma_model_id 解析为 /v1/models 中的完整 ID（带 provider 前缀）。
    解析结果同步回 settings（含 compiler 模型），供本进程后续使用。"""
    configured = settings.oma_model_id
    if not configured:
        return configured
    resolved = oma.resolve_model(configured)
    if resolved != configured:
        log.info("model 解析: %s -> %s", configured, resolved)
        settings.oma_model_id = resolved
        if not settings.oma_compiler_model_id or settings.oma_compiler_model_id == configured:
            settings.oma_compiler_model_id = resolved
    return resolved


def ensure_environment(oma: OMAClient, settings: Settings) -> dict[str, Any]:
    """复用 OMA_ENVIRONMENT_ID 或同名环境，否则创建。"""
    if settings.oma_environment_id:
        # 信任配置中已有的 ID，不再列出
        log.info("environment: 使用配置 ID %s", settings.oma_environment_id)
        return {"id": settings.oma_environment_id, "source": "configured"}
    name = settings.oma_environment_name
    env = oma.find_environment_by_name(name)
    if env:
        log.info("environment: 复用同名 %s id=%s", name, env.get("id"))
        return env
    env = oma.create_environment(name=name, description="OMA KB Assistant cloud runtime")
    log.info("environment: 新建 %s id=%s", name, env.get("id"))
    return env


def ensure_agent(
    oma: OMAClient,
    settings: Settings,
    *,
    name: str,
    system: str,
    tools: list[dict[str, Any]],
    description: str,
    model: str | None = None,
) -> dict[str, Any]:
    """按名称复用并更新（upsert）专用 Agent，确保 tools/system 为所需配置。"""
    model = model or settings.oma_model_id
    existing = None
    if settings.oma_agent_id and name == settings.oma_agent_name:
        # 仅当脚本使用默认 smoke 名时才考虑配置中的 agent id
        pass
    existing = oma.find_agent_by_name(name)
    if existing:
        aid = existing.get("id")
        version = existing.get("version")
        log.info("agent: 复用同名 %s id=%s version=%s，更新配置", name, aid, version)
        return _update_agent(oma, aid, version, name=name, model=model, system=system, tools=tools, description=description)
    agent = oma.create_agent(name=name, model=model, system=system, tools=tools, description=description, metadata={"created_by": "oma-kb-assistant"})
    log.info("agent: 新建 %s id=%s version=%s", name, agent.get("id"), agent.get("version"))
    return agent


def _update_agent(
    oma: OMAClient,
    agent_id: str,
    version: int | None,
    *,
    name: str,
    model: str,
    system: str,
    tools: list[dict[str, Any]],
    description: str,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": name,
        "model": {"id": model, "speed": "standard"},
        "system": system,
        "description": description,
        "tools": tools,
        "mcp_servers": [],
        "skills": [],
        "multiagent": None,
    }
    if version is not None:
        body["version"] = version
    return oma._request("POST", f"/v1/agents/{agent_id}", params={"beta": "true"}, body=body)


def resolve_environment_id(env: dict[str, Any]) -> str:
    eid = env.get("id") or env.get("environment_id")
    if not eid:
        raise OMAError(0, "(environment)", "环境缺少 id")
    return eid


def resolve_agent_id_version(agent: dict[str, Any]) -> tuple[str, int | None]:
    aid = agent.get("id") or agent.get("agent_id")
    if not aid:
        raise OMAError(0, "(agent)", "智能体缺少 id")
    return aid, agent.get("version")
