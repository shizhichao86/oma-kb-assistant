"""效果验证（T07）：对 assessment 空间跑 P01–P09，oma-docs 跑 3 题。

每题独立 Session（P06 两轮复用同一 Session）。保留问题、实际回答、引用、工具轨迹、
版本、耗时与检查结果。检查点仅用于评测，不写进 Prompt/知识库。
区分程序检查（引用是否命中期望来源）与语义复核（标 pending_manual）。

运行：python -m scripts.evaluate --space assessment
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from kb.config import get_settings
from kb.knowledge_service import KnowledgeService
from kb.logging_util import setup_logging
from kb.oma_client import OMAError, OMAClient
from kb.provision import ensure_agent, ensure_environment, resolve_agent_id_version, resolve_environment_id
from kb.session_loop import run_turn
from kb.store import SpaceStore
from scripts.ask import verify_citations
from scripts.register_agent import ANALYST_SYSTEM

# P01–P09（assessment 空间）。expected_sources 为期望命中的 D 文档；keywords 为轻量关键词检查。
QUESTIONS: list[dict[str, Any]] = [
    {"id": "P01", "question": "我用 V1，昨天生成的报告去哪里下载？",
     "expected_sources": ["D03"], "keywords": ["文件", "下载"], "round2": None},
    {"id": "P02", "question": "我把原表上传了，让助手整理后，原表会被覆盖吗？",
     "expected_sources": ["D01"], "keywords": ["只读", "另存"], "round2": None},
    {"id": "P03", "question": "我用 V2，把下载时那个 blob: 地址发给同事，他打不开。怎么把报告交给他？",
     "expected_sources": ["D02", "D04"], "keywords": ["下载", "附件"], "round2": None},
    {"id": "P04", "question": "助手说表格改好了，V2 里我只看到上传的那份，怎样才能拿到改好的？",
     "expected_sources": ["D01", "D04"], "keywords": ["输出", "工作成果"], "round2": None},
    {"id": "P05", "question": "手册叫我点「文件」，我用 V2，页面上没有。",
     "expected_sources": ["D03", "D04"], "keywords": ["版本", "工作成果"], "round2": None},
    {"id": "P06", "question": "我在原会话里了，点哪里下载？",
     "expected_sources": ["D04"], "keywords": ["版本", "工作成果"],
     "round2": {"question": "我用的是 V2。", "expected_sources": ["D04"], "keywords": ["工作成果", "下载"]}},
    {"id": "P07", "question": "标准工作区的报告留十天再下载，来得及吗？",
     "expected_sources": ["D05", "D06"], "keywords": ["冲突", "7", "30"], "round2": None},
    {"id": "P08", "question": "任务运行到一半就停了，没写完的报告一定能下载吗？",
     "expected_sources": ["D01"], "keywords": ["输出", "完整"], "round2": None},
    {"id": "P09", "question": "我用 V2，标准工作区里 8 天前生成的报告现在找不到，是不是已经过期了？",
     "expected_sources": ["D05", "D06", "D04"], "keywords": ["冲突", "工作成果"], "round2": None},
]

OMA_QUESTIONS: list[dict[str, Any]] = [
    {"id": "Q01", "question": "Agent 和 Session 有什么区别？", "kind": "基础概念"},
    {"id": "Q02", "question": "如何创建一个带自定义工具的智能体并启动会话？", "kind": "跨主题操作"},
    {"id": "Q03", "question": "OMA 支持向量数据库或图数据库吗？", "kind": "知识不足"},
]


def _expected_evidence_ids(store: SpaceStore, sources: list[str]) -> list[str]:
    evs = store.read_evidence()
    return [e.evidence_id for e in evs if e.source_id in sources]


def _program_check(answer: str, citations: dict[str, Any], expected_eids: list[str], keywords: list[str]) -> dict[str, Any]:
    cited = set(citations.get("cited", []))
    expected_hit = sorted(cited & set(expected_eids))
    expected_miss = sorted(set(expected_eids) - cited)
    kw_hit = [k for k in keywords if k in answer]
    return {
        "expected_eids": expected_eids,
        "expected_hit": expected_hit,
        "expected_miss": expected_miss,
        "cited_expected_any": len(expected_hit) > 0,
        "keywords": keywords,
        "keyword_hit": kw_hit,
        "all_verified": citations.get("all_valid", False),
        "semantic_review": "pending_manual",
    }


def run_one(ask_fn, store: SpaceStore, q: dict[str, Any], *, sid: str = "(local)") -> dict[str, Any]:
    rounds_out: list[dict[str, Any]] = []
    history: list = []  # 本地 Agent Loop 多轮上下文
    session_tool_outputs: list[str] = []  # 跨轮累计：多轮复用同一会话的知识

    for rq in [q] + ([q["round2"]] if q.get("round2") else []):
        turn = ask_fn(rq["question"], history)
        session_tool_outputs.extend(c.result or "" for c in turn.tool_calls)
        # 多轮时引用可来自此前轮次的工具返回（同一会话已检索的知识）
        cite = verify_citations(turn.text, session_tool_outputs)
        expected_sources = rq.get("expected_sources", [])
        expected_eids = _expected_evidence_ids(store, expected_sources)
        chk = _program_check(turn.text, cite, expected_eids, rq.get("keywords", []))
        rounds_out.append({
            "question": rq["question"],
            "answer": turn.text,
            "stop_reason": turn.stop_reason,
            "elapsed": turn.elapsed,
            "ended_normally": turn.ended_normally,
            "tool_trace": [{"name": c.name, "input": c.input} for c in turn.tool_calls],
            "citations": cite,
            "check": chk,
            "error": turn.error,
        })

    res = {
        "id": q["id"], "session_id": sid,
        "expected_sources": q.get("expected_sources"),
        "rounds": rounds_out,
        "passed_program": all(r["check"]["cited_expected_any"] and r["check"]["all_verified"] for r in rounds_out),
    }
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="评测")
    ap.add_argument("--space", default="assessment")
    ap.add_argument("--include-oma", action="store_true", help="评测 oma-docs 3 题")
    ap.add_argument("--mode", choices=["auto", "local", "oma"], default="auto")
    args = ap.parse_args(argv)

    setup_logging()
    settings = get_settings()
    use_local = args.mode == "local" or (args.mode == "auto" and settings.has_llm())
    if use_local and not settings.has_llm():
        print("[blocked] --mode local 但缺少 LLM_*", file=sys.stderr); return 1
    if not use_local and (not settings.has_credentials() or not settings.oma_model_id):
        print("[blocked] 缺少 OMA 凭据（或用 --mode local + LLM_*）", file=sys.stderr); return 1
    store = SpaceStore(args.space, settings.kb_root_abs)
    ks = KnowledgeService(store)
    if not ks.has_snapshot():
        print(f"[blocked] 空间 {args.space} 无快照，请先 build --compile", file=sys.stderr)
        return 1

    report: dict[str, Any] = {
        "task": "T07-evaluate", "space": args.space,
        "mode": "local" if use_local else "oma",
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "model": settings.llm_model_for("analyst") if use_local else settings.oma_model_id,
        "snapshot": store.read_current(),
        "results": [], "status": "not_run",
    }
    try:
        if use_local:
            from kb.llm_client import LLMClient
            from kb.agent_loop import run_agent_turn
            llm = LLMClient(settings, model_role="analyst")
            questions = OMA_QUESTIONS if (args.include_oma and args.space == "oma-docs") else list(QUESTIONS)
            for q in questions:
                print(f"[eval] {q['id']}: {q['question'][:40]}")
                r = run_one(lambda question, history: run_agent_turn(llm, ks, question, history=history), store, q)
                report["results"].append(r)
                print(f"  -> passed_program={r['passed_program']} citations={r['rounds'][-1]['citations']['cited']}")
            llm.close()
        else:
            with OMAClient(settings) as oma:
                env = ensure_environment(oma, settings)
                env_id = resolve_environment_id(env)
                agent = ensure_agent(oma, settings, name="kb-analyst", system=ANALYST_SYSTEM,
                                     # NOTE: brain mode 不支持 custom tool；OMA 部署走 deploy_oma（MCP）。此分支待 messages 后端模型可用时启用。
                                     tools=ks.agent_tools(), description="OMA KB Assistant 产品问答分析师")
                agent_id, agent_version = resolve_agent_id_version(agent)
                questions = OMA_QUESTIONS if (args.include_oma and args.space == "oma-docs") else list(QUESTIONS)
                for q in questions:
                    print(f"[eval] {q['id']}: {q['question'][:40]}")
                    sid_holder = {}
                    def ask(question, history, _oma=oma, _id=agent_id, _eid=env_id, _v=agent_version, _d=ks.as_dispatcher(), _sid=sid_holder, _qid=q["id"]):
                        if not _sid.get("id"):
                            s = _oma.create_session(agent_id=_id, environment_id=_eid, agent_version=_v, title=f"eval {_qid}", metadata={"eval": _qid})
                            _sid["id"] = s.get("id") or s.get("session_id")
                        return run_turn(_oma, session_id=_sid["id"], user_text=question, tool_handler=_d)
                    r = run_one(ask, store, q, sid=sid_holder.get("id", "(oma)"))
                    report["results"].append(r)
                    print(f"  -> passed_program={r['passed_program']} citations={r['rounds'][-1]['citations']['cited']}")

        n_pass = sum(1 for r in report["results"] if r["passed_program"])
        report["status"] = "done"
        report["summary"] = {"total": len(report["results"]), "program_pass": n_pass}
    except OMAError as exc:
        report["status"] = "failed"; report["error"] = str(exc)
        print(f"[failed] {exc}", file=sys.stderr)
    except Exception as exc:  # noqa: BLE001
        report["status"] = "failed"; report["error"] = f"{exc!r}"
        print(f"[failed] {exc!r}", file=sys.stderr)

    _save_report(report, args.space)
    print(f"[summary] {report.get('summary')}")
    return 0 if report["status"] == "done" else 1


def _save_report(report: dict[str, Any], space: str) -> None:
    settings = get_settings()
    d = settings.kb_root_abs / "eval"
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"evaluate_{space}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    # 同时写一份 Markdown 便于核验
    md = _render_md(report)
    (d / path.name.replace(".json", ".md")).write_text(md, encoding="utf-8")
    print(f"[report] {path}")


def _render_md(report: dict[str, Any]) -> str:
    lines = [f"# 评测报告 {report.get('space')} {report.get('timestamp')}", ""]
    lines.append(f"模型：{report.get('model')}  快照：{report.get('snapshot')}  状态：{report.get('status')}")
    if report.get("summary"):
        lines.append(f"程序检查通过：{report['summary']['program_pass']}/{report['summary']['total']}")
    lines.append("")
    for r in report["results"]:
        lines.append(f"## {r['id']}  (session {r.get('session_id')})")
        for rd in r["rounds"]:
            lines.append(f"**问**：{rd['question']}")
            lines.append(f"\n**答**：{rd.get('answer','')}")
            chk = rd.get("check", {})
            lines.append(f"\n**检查**：期望证据={chk.get('expected_eids')} 命中={chk.get('expected_hit')} 未命中={chk.get('expected_miss')}；"
                         f"引用全部验证={chk.get('all_verified')}；关键词={chk.get('keyword_hit')}；语义={chk.get('semantic_review')}")
            lines.append(f"\n工具：{[t['name'] for t in rd.get('tool_trace', [])]}  耗时={rd.get('elapsed')}s\n")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
