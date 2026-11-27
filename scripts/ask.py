"""正式问答 CLI（T05）：绑定空间 → 注册/复用 Agent → 新建或复用 Session → 工具往返。

用法：
  python -m scripts.ask --space assessment --question "我用 V1，昨天生成的报告去哪里下载？"
  python -m scripts.ask --space assessment --session <id> --question "（多轮补充）我用的是 V2"

引用核查：答案中的 [Exxxx] 必须出现在本轮工具返回中，否则标未验证。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from typing import Any

from kb.config import get_settings
from kb.knowledge_service import KnowledgeService
from kb.logging_util import setup_logging
from kb.oma_client import OMAError, OMAClient
from kb.provision import ensure_agent, ensure_environment, resolve_agent_id_version, resolve_environment_id
from kb.session_loop import run_turn
from kb.store import SpaceStore
from scripts.register_agent import ANALYST_SYSTEM

CITATION_RE = re.compile(r"\[(E\d{4,})\]")
EVID_RE = re.compile(r"E\d{4,}")


def verify_citations(answer: str, tool_outputs: list[str]) -> dict[str, Any]:
    from kb.citations import verify_citations as _vc
    return _vc(answer, tool_outputs)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="知识库问答")
    ap.add_argument("--space", required=True)
    ap.add_argument("--question", required=True)
    ap.add_argument("--session", default=None, help="复用已有 session（多轮，OMA 模式）")
    ap.add_argument("--agent-name", default="kb-analyst")
    ap.add_argument("--mode", choices=["auto", "local", "oma"], default="auto",
                    help="auto=有 LLM_* 用本地 Agent Loop，否则 OMA；local=强制本地；oma=强制 OMA")
    ap.add_argument("--stream", action="store_true", help="local 模式下逐 token 流式打印回答")
    args = ap.parse_args(argv)

    setup_logging()
    settings = get_settings()
    use_local = args.mode == "local" or (args.mode == "auto" and settings.has_llm())
    if use_local and not settings.has_llm():
        print("[blocked] --mode local 但缺少 LLM_* 凭据", file=sys.stderr)
        return 1
    if not use_local and (not settings.has_credentials() or not settings.oma_model_id):
        print("[blocked] 缺少 OMA 凭据或 OMA_MODEL_ID（或用 --mode local + LLM_*）", file=sys.stderr)
        return 1

    store = SpaceStore(args.space, settings.kb_root_abs)
    ks = KnowledgeService(store)
    if not ks.has_snapshot():
        print(f"[blocked] 空间 {args.space} 无有效快照，请先运行 build --compile", file=sys.stderr)
        return 1

    result: dict[str, Any] = {
        "task": "T05-ask", "space": args.space, "question": args.question,
        "mode": "local" if use_local else "oma",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "status": "not_run",
    }
    try:
        if use_local:
            from kb.llm_client import LLMClient
            from kb.agent_loop import run_agent_turn, run_agent_turn_stream
            with LLMClient(settings, model_role="analyst") as llm:
                if args.stream:
                    holder: dict = {}
                    print("[stream] ", end="", flush=True)
                    for piece in run_agent_turn_stream(llm, ks, args.question, holder=holder):
                        sys.stdout.write(piece); sys.stdout.flush()
                    print()
                    turn = holder.get("result")
                else:
                    turn = run_agent_turn(llm, ks, args.question)
            cite = verify_citations(turn.text, [c.result or "" for c in turn.tool_calls])
            result.update({
                "answer": turn.text, "stop_reason": turn.stop_reason, "elapsed": turn.elapsed,
                "ended_normally": turn.ended_normally,
                "tool_trace": [{"name": c.name, "input": c.input, "output_len": len(c.result or "")} for c in turn.tool_calls],
                "citations": cite, "error": turn.error, "model": settings.llm_model_for("analyst"),
            })
            ok = turn.ended_normally and bool(turn.text) and not turn.error
            result["status"] = "passed" if ok else "failed"
            print(f"[mode] local agent_loop (model={settings.llm_model_for('analyst')})")
            print(f"[answer] ({turn.elapsed}s, rounds={len(turn.trace)})")
            print(turn.text)
            print(f"[tools] {len(turn.tool_calls)} 次: {[c.name for c in turn.tool_calls]}")
            print(f"[citations] 引用={cite['cited']} 已验证={cite['verified']} 未验证={cite['unverified']}")
            if not ok:
                print(f"[failed] error={turn.error}", file=sys.stderr)
        else:
            dispatcher = ks.as_dispatcher()
            with OMAClient(settings) as oma:
                env = ensure_environment(oma, settings)
                env_id = resolve_environment_id(env)
                agent = ensure_agent(
                    oma, settings, name=args.agent_name,
                    # NOTE: brain mode 不支持 custom tool；OMA 部署走 deploy_oma（MCP）。此分支待 messages 后端模型可用时启用。
                    system=ANALYST_SYSTEM, tools=ks.agent_tools(),
                    description="OMA KB Assistant 产品问答分析师",
                )
                agent_id, agent_version = resolve_agent_id_version(agent)
                result["agent_id"] = agent_id
                if args.session:
                    session_id = args.session
                else:
                    sess = oma.create_session(agent_id=agent_id, environment_id=env_id,
                                              agent_version=agent_version, title=f"ask {args.space}",
                                              metadata={"space": args.space})
                    session_id = sess.get("id") or sess.get("session_id")
                result["session_id"] = session_id
                turn = run_turn(oma, session_id=session_id, user_text=args.question, tool_handler=dispatcher)
                cite = verify_citations(turn.text, [c.result or "" for c in turn.tool_calls])
                result.update({
                    "answer": turn.text, "stop_reason": turn.stop_reason, "elapsed": turn.elapsed,
                    "ended_normally": turn.ended_normally,
                    "tool_trace": [{"name": c.name, "input": c.input, "output_len": len(c.result or "")} for c in turn.tool_calls],
                    "citations": cite, "error": turn.error,
                })
                ok = turn.ended_normally and bool(turn.text) and not turn.error
                result["status"] = "passed" if ok else "failed"
                print(f"[session] {session_id}")
                print(f"[answer] ({turn.elapsed}s, stop={turn.stop_reason})")
                print(turn.text)
                print(f"[tools] {len(turn.tool_calls)} 次: {[c.name for c in turn.tool_calls]}")
                print(f"[citations] 引用={cite['cited']} 已验证={cite['verified']} 未验证={cite['unverified']}")
                if not ok:
                    print(f"[failed] error={turn.error}", file=sys.stderr)

    except OMAError as exc:
        result["status"] = "failed"; result["error"] = str(exc)
        print(f"[failed] {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        result["status"] = "failed"; result["error"] = f"{exc!r}"
        print(f"[failed] {exc!r}", file=sys.stderr)

    _save_log(result, args.space)
    return 0 if result.get("status") == "passed" else 1


def _save_log(result: dict[str, Any], space: str) -> None:
    settings = get_settings()
    log_dir = settings.kb_root_abs / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    safe_q = re.sub(r"[^\w一-龥]", "_", result.get("question", "")[:20])
    path = log_dir / f"ask_{space}_{safe_q}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[log] {path}")


if __name__ == "__main__":
    sys.exit(main())
