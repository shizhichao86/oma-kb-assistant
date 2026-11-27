"""T01 — OMA 连接冒烟测试。

验证：工作区 Key + 模型（/v1/models）；创建/复用专用 Environment、Agent、Session；
发送 user.message 并收到真实回答，以 session.status_idle/end_turn 正常结束。

运行：python -m scripts.smoke_oma
凭据缺失时标记 blocked，不伪造通过。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from kb.config import get_settings
from kb.logging_util import setup_logging
from kb.oma_client import OMAError, OMAClient
from kb.provision import ensure_agent, ensure_environment, resolve_agent_id_version, resolve_environment_id, resolve_model
from kb.session_loop import run_turn

HELLO_QUESTION = "你好，这是 OMA 知识库助手的连通性测试。请用一句话确认你收到了这条消息，并说明你当前无法访问任何外部文件或知识库。"

SMOKE_SYSTEM = (
    "你是 OMA 知识库助手的连通性测试智能体。你没有任何工具，也不要编造信息。"
    "收到消息后用一句中文确认即可。"
)


def run() -> dict[str, Any]:
    setup_logging()
    settings = get_settings()
    result: dict[str, Any] = {
        "task": "T01-smoke_oma",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "status": "not_run",
    }

    if not settings.has_credentials():
        result["status"] = "blocked"
        result["reason"] = "缺少 OMA_BASE_URL 或 OMA_API_KEY，请复制 .env.example 为 .env 并填写凭据"
        print("[blocked] " + result["reason"], file=sys.stderr)
        return result

    if not settings.oma_model_id:
        result["status"] = "blocked"
        result["reason"] = "缺少 OMA_MODEL_ID，请在 .env 填写 /v1/models 返回的模型 ID"
        print("[blocked] " + result["reason"], file=sys.stderr)
        return result

    try:
        with OMAClient(settings) as oma:
            # 1. 模型
            models = oma.list_models()
            model_ids = [m.get("id") for m in models]
            result["models_count"] = len(models)
            result["model_ids"] = model_ids
            resolved_model = resolve_model(oma, settings)
            result["resolved_model"] = resolved_model
            result["configured_model_present"] = resolved_model in model_ids
            print(f"[models] 共 {len(models)} 个; 解析后 model={resolved_model} present={result['configured_model_present']}")
            if models and not result["configured_model_present"]:
                print(f"[warn] model {resolved_model} 仍不在列表中，继续尝试", file=sys.stderr)

            # 2. 环境
            env = ensure_environment(oma, settings)
            env_id = resolve_environment_id(env)
            result["environment_id"] = env_id
            result["environment_source"] = env.get("source", "listed/created")
            print(f"[env] id={env_id} ({result['environment_source']})")

            # 3. 智能体（无工具，仅连通性）
            agent = ensure_agent(
                oma, settings,
                name=settings.oma_agent_name,
                system=SMOKE_SYSTEM,
                tools=[],
                description="OMA KB Assistant connectivity smoke agent",
            )
            agent_id, agent_version = resolve_agent_id_version(agent)
            result["agent_id"] = agent_id
            result["agent_version"] = agent_version
            print(f"[agent] id={agent_id} version={agent_version}")

            # 4. 会话
            session = oma.create_session(
                agent_id=agent_id,
                environment_id=env_id,
                agent_version=agent_version,
                title="T01 smoke",
                metadata={"task": "T01"},
            )
            session_id = session.get("id") or session.get("session_id")
            result["session_id"] = session_id
            result["session_status_initial"] = session.get("status")
            print(f"[session] id={session_id} status={session.get('status')}")

            # 5. 问答往返
            turn = run_turn(oma, session_id=session_id, user_text=HELLO_QUESTION)
            result["answer"] = turn.text
            result["stop_reason"] = turn.stop_reason
            result["elapsed"] = turn.elapsed
            result["ended_normally"] = turn.ended_normally
            result["tool_calls"] = [
                {"name": c.name, "error": c.error} for c in turn.tool_calls
            ]
            result["trace_summary"] = [t.get("type") for t in turn.trace]
            result["error"] = turn.error
            result["sdk_version"] = _sdk_version()

            ok = turn.ended_normally and turn.text and not turn.error
            result["status"] = "passed" if ok else "failed"
            print(f"[answer] ({turn.elapsed}s) stop={turn.stop_reason}")
            print(f"[answer] {turn.text[:500]}")
            if not ok:
                print(f"[failed] error={turn.error} trace={result['trace_summary']}", file=sys.stderr)

    except OMAError as exc:
        result["status"] = "failed"
        result["error"] = str(exc)
        print(f"[failed] OMAError: {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        result["status"] = "failed"
        result["error"] = f"{exc!r}"
        print(f"[failed] {exc!r}", file=sys.stderr)

    _save_log(result)
    return result


def _sdk_version() -> str:
    try:
        import anthropic
        return anthropic.__version__
    except Exception:  # noqa: BLE001
        return "unknown"


def _save_log(result: dict[str, Any]) -> None:
    settings = get_settings()
    log_dir = settings.kb_root_abs / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"smoke_oma_{time.strftime('%Y%m%d_%H%M%S')}.json"
    safe = {k: v for k, v in result.items() if k != "error" or v}
    path.write_text(json.dumps(safe, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[log] {path}")


if __name__ == "__main__":
    res = run()
    sys.exit(0 if res.get("status") == "passed" else 1)
