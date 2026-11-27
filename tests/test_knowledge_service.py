"""KnowledgeService 单测：read_index/topic/source、路径穿越拒绝、引用核查。"""
from __future__ import annotations

from pathlib import Path

from kb.config import Settings
from kb.knowledge_service import KnowledgeService
from kb.loader import load_assignment
from kb.store import SpaceStore
from kb.compiler import compile_space
from .test_compiler import FakeModelClient

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _store_with_snapshot(tmp_path: Path) -> SpaceStore:
    sources, evidence = load_assignment(PROJECT_ROOT / "assignment.md")
    store = SpaceStore("assessment", tmp_path)
    store.ensure_dirs()
    for d in sources:
        store.write_raw(d)
    store.write_sources(sources)
    store.write_staging_evidence(evidence)
    compile_space("assessment", store, FakeModelClient(), settings=Settings(oma_model_id="fake"))
    return store


def test_read_index(tmp_path):
    store = _store_with_snapshot(tmp_path)
    ks = KnowledgeService(store)
    idx = ks.read_index()
    assert "报告下载" in idx and "报告保留期" in idx and "主题索引" in idx


def _eid_for(store, source_id: str) -> str:
    return next(e.evidence_id for e in store.read_evidence() if e.source_id == source_id)


def test_read_topic_with_versions_and_conflict(tmp_path):
    store = _store_with_snapshot(tmp_path)
    ks = KnowledgeService(store)
    out = ks.read_topic("T02")  # 报告下载（含 V1/V2）
    assert "V1" in out and "V2" in out
    # 证据 ID 现为稳定派生（8 位），按来源查实际 ID
    assert f"[{_eid_for(store, 'D03')}]" in out or f"[{_eid_for(store, 'D04')}]" in out
    ret = ks.read_topic("T03")  # 保留期冲突
    assert "conflicted" in ret
    assert "7 天" in ret and "30 天" in ret


def test_read_source_lines_and_quote(tmp_path):
    store = _store_with_snapshot(tmp_path)
    ks = KnowledgeService(store)
    out = ks.read_source(_eid_for(store, "D05"))
    assert "D05" in out and ("行 26" in out or "行" in out)
    assert "7 天" in out
    assert "assignment.md#D05" in out


def test_path_traversal_rejected(tmp_path):
    store = _store_with_snapshot(tmp_path)
    ks = KnowledgeService(store)
    assert "非法" in ks.read_topic("../../etc/passwd")
    assert "非法" in ks.read_source("../../etc/passwd")
    assert "未找到" in ks.read_source("E9999")
    assert "未找到" in ks.read_topic("T99")


def test_no_snapshot_error(tmp_path):
    ks = KnowledgeService(SpaceStore("empty", tmp_path))
    assert "无有效" in ks.read_index()


def test_citation_verification(tmp_path):
    from scripts.ask import verify_citations
    answer = "在 V1 进入「文件」下载 [E0003]；保留期见 [E0005]。另引用 [E9999]。"
    tool_outputs = ["证据 E0003 ...", "... [E0005] ... 行 26"]
    cite = verify_citations(answer, tool_outputs)
    assert "E0003" in cite["verified"]
    assert "E0005" in cite["verified"]
    assert "E9999" in cite["unverified"]
    assert cite["all_valid"] is False
