"""agent_loop 单测：FakeLLM 驱动 read_index→read_topic→回答，验证工具往返与引用核查。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from kb.agent_loop import run_agent_turn
from kb.compiler import compile_space
from kb.config import Settings
from kb.knowledge_service import KnowledgeService
from kb.loader import load_assignment
from kb.store import SpaceStore
from .test_compiler import FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _store(tmp_path: Path) -> SpaceStore:
    sources, evidence = load_assignment(PROJECT_ROOT / "assignment.md")
    store = SpaceStore("assessment", tmp_path)
    store.ensure_dirs()
    for d in sources:
        store.write_raw(d)
    store.write_sources(sources)
    store.write_staging_evidence(evidence)
    compile_space("assessment", store, FakeModelClient(), settings=Settings(oma_model_id="fake"))
    return store


class FakeLLM:
    """脚本化 chat_turn：先调 read_index，再 read_topic，最后给带引用的回答。"""

    def __init__(self, cite_eid: str = "E0001"):
        self.settings = SimpleNamespace(llm_max_tool_rounds=8)
        self.i = 0
        self.cite_eid = cite_eid

    def chat_turn(self, *, messages, system=None, tools=None, tool_choice=None, model=None, max_tokens=2048):
        seq = [
            {"content_text": "", "tool_calls": [{"id": "t1", "name": "read_index", "input": {}}], "stop_reason": "tool_calls"},
            {"content_text": "", "tool_calls": [{"id": "t2", "name": "read_topic", "input": {"topic_id": "T01"}}], "stop_reason": "tool_calls"},
            {"content_text": f"根据 [{self.cite_eid}]，用户上传文件作为只读副本，不覆盖原表。", "tool_calls": [], "stop_reason": "end_turn"},
        ]
        r = seq[min(self.i, len(seq) - 1)]
        self.i += 1
        return r


def test_agent_loop_tool_retrieval_and_citation(tmp_path):
    store = _store(tmp_path)
    # 用真实的稳定 evidence_id，使引用核查能命中工具返回
    real_eid = next(e.evidence_id for e in store.read_evidence() if e.source_id == "D01")
    ks = KnowledgeService(store)
    turn = run_agent_turn(FakeLLM(cite_eid=real_eid), ks, "原表会被覆盖吗？")
    assert turn.ended_normally
    assert f"[{real_eid}]" in turn.text
    names = [c.name for c in turn.tool_calls]
    assert "read_index" in names and "read_topic" in names
    # 引用核查：real_eid 应在工具返回中（read_topic 返回含该 [Exxx]）
    cite = [t for t in turn.trace if isinstance(t, dict) and "citations" in t][0]["citations"]
    assert real_eid in cite["verified"]


def test_agent_loop_max_rounds(tmp_path):
    store = _store(tmp_path)
    ks = KnowledgeService(store)

    class LoopLLM(FakeLLM):
        def chat_turn(self, **kw):
            return {"content_text": "", "tool_calls": [{"id": "x", "name": "read_index", "input": {}}], "stop_reason": "tool_calls"}

    turn = run_agent_turn(LoopLLM(), ks, "x", max_rounds=2)
    assert turn.error and "max_rounds" in turn.error
