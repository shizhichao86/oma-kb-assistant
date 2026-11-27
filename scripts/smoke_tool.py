"""T02 — Custom Tool 最小闭环（关键风险）。

证明真实工具往返：
1. 本地生成一份含随机识别码的 Markdown（识别码不进入 Prompt）；
2. 注册 read_demo 自定义工具，创建/复用带该工具的 Agent；
3. 让 Agent 调用 read_demo 并回报识别码；
4. 校验 Agent 回答中包含真实识别码 → 工具往返成立。

运行：python -m scripts.smoke_tool
"""
from __future__ import annotations

import json
import secrets
import sys
import time
from pathlib import Path
from typing import Any

from kb.config import get_settings
from kb.logging_util import setup_logging
from kb.oma_client import OMAError, OMAClient
from kb.provision import ensure_agent, ensure_environment, resolve_agent_id_version, resolve_environment_id, resolve_model
from kb.session_loop import run_turn
from kb.tool_dispatcher import ToolDispatcher

TOOL_AGENT_NAME = "kb-tool-smoke"
DEMO_PROMPT = (
    "你是 OMA 知识库助手的工具闭环测试智能体。你有一个工具 read_demo，"
    "可读取本地一份演示文档（你无法直接看到其内容）。"
    "请调用 read_demo 获取文档，然后把文档中提到的「识别码」原样告诉用户。"
    "不要编造识别码，也不要声称你已知道内容。"
)
DEMO_QUESTION = "请用 read_demo 读取演示文档，并把里面的识别码告诉我。"


def _make_demo_file() -> tuple[Path, str]:
    settings = get_settings()
    demo_dir = settings.kb_root_abs / "demo"
    demo_dir.mkdir(parents=True, exist_ok=True)
    code = "KBDEMO-" + secrets.token_hex(4)
    content = (
        "# OMA 工具闭环演示文档\n\n"
        "本文件由本地 Python 生成，内容不包含在智能体 Prompt 中。\n\n"
        f"识别码：{code}\n\n"
        "请将上面的识别码原样回报。\n"
    )
    path = demo_dir / f"demo_{time.strftime('%Y%m%d_%H%M%S')}.md"
    path.write_text(content, encoding="utf-8")
    return path, code


def run() -> dict[str, Any]:
    setup_logging()
    settings = get_settings()
    result: dict[str, Any] = {
        "task": "T02-smoke_tool",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "status": "not_run",
    }

    if not settings.has_credentials() or not settings.oma_model_id:
        result["status"] = "blocked"
        result["reason"] = "缺少凭据或 OMA_MODEL_ID（先通过 T01）"
        print("[blocked] " + result.get("reason", ""), file=sys.stderr)
        return result

    demo_path, code = _make_demo_file()
    result["demo_file"] = str(demo_path)
    result["recognition_code"] = code
    print(f"[demo] file={demo_path} code={code}")

    def read_demo(_: dict[str, Any]) -> str:
        return demo_path.read_text(encoding="utf-8")

    dispatcher = ToolDispatcher()
    dispatcher.register(
        "read_demo",
        read_demo,
        description="读取本地一份演示文档，返回其完整 Markdown 文本，其中包含一个唯一识别码。该工具不接受任何参数。",
        input_schema={"type": "object", "properties": {}, "required": []},
    )

    try:
        with OMAClient(settings) as oma:
            resolve_model(oma, settings)
            env = ensure_environment(oma, settings)
            env_id = resolve_environment_id(env)
            agent = ensure_agent(
                oma, settings,
                name=TOOL_AGENT_NAME,
                system=DEMO_PROMPT,
                tools=dispatcher.agent_tools(),
                description="OMA KB Assistant custom-tool smoke agent",
            )
            agent_id, agent_version = resolve_agent_id_version(agent)
            result["agent_id"] = agent_id
            result["agent_version"] = agent_version
            result["tools"] = dispatcher.tool_names()
            print(f"[agent] id={agent_id} tools={dispatcher.tool_names()}")

            session = oma.create_session(
                agent_id=agent_id,
                environment_id=env_id,
                agent_version=agent_version,
                title="T02 tool smoke",
                metadata={"task": "T02"},
            )
            session_id = session.get("id") or session.get("session_id")
            result["session_id"] = session_id
            print(f"[session] id={session_id}")

            turn = run_turn(
                oma, session_id=session_id,
                user_text=DEMO_QUESTION,
                tool_handler=dispatcher,
            )
            result["answer"] = turn.text
            result["stop_reason"] = turn.stop_reason
            result["elapsed"] = turn.elapsed
            result["ended_normally"] = turn.ended_normally
            result["tool_calls"] = [
                {
                    "name": c.name,
                    "input": c.input,
                    "output_len": len(c.result) if c.result else 0,
                    "error": c.error,
                }
                for c in turn.tool_calls
            ]
            result["trace_summary"] = [t.get("type") for t in turn.trace]
            result["error"] = turn.error

            called_read_demo = any(c.name == "read_demo" for c in turn.tool_calls)
            code_in_answer = code in turn.text
            result["called_read_demo"] = called_read_demo
            result["code_in_answer"] = code_in_answer
            ok = (
                turn.ended_normally
                and called_read_demo
                and code_in_answer
                and not turn.error
            )
            result["status"] = "passed" if ok else "failed"
            print(f"[answer] ({turn.elapsed}s) stop={turn.stop_reason} tools={len(turn.tool_calls)}")
            print(f"[answer] {turn.text[:500]}")
            print(f"[check] called_read_demo={called_read_demo} code_in_answer={code_in_answer}")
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


def _save_log(result: dict[str, Any]) -> None:
    settings = get_settings()
    log_dir = settings.kb_root_abs / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / f"smoke_tool_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[log] {path}")


if __name__ == "__main__":
    res = run()
    sys.exit(0 if res.get("status") == "passed" else 1)
