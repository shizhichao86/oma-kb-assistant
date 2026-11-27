"""evaluate 程序检查单测：期望证据命中、关键词、引用验证。"""
from __future__ import annotations

from pathlib import Path

from kb.config import Settings
from kb.compiler import compile_space
from kb.knowledge_service import KnowledgeService
from kb.loader import load_assignment
from kb.store import SpaceStore
from scripts.evaluate import _expected_evidence_ids, _program_check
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


def _eid_for(store, source_id: str) -> str:
    return next(e.evidence_id for e in store.read_evidence() if e.source_id == source_id)


def test_expected_evidence_by_source(tmp_path):
    store = _store(tmp_path)
    eids = _expected_evidence_ids(store, ["D03", "D04"])
    # 证据 ID 为稳定派生（8 位），按来源查实际 ID
    assert _eid_for(store, "D03") in eids and _eid_for(store, "D04") in eids


def test_program_check_hit_and_miss(tmp_path):
    store = _store(tmp_path)
    expected = _expected_evidence_ids(store, ["D05", "D06"])
    d05 = _eid_for(store, "D05")
    citations = {"cited": [d05], "verified": [d05], "unverified": [], "all_valid": True}
    chk = _program_check("保留 7 天与 30 天冲突。", citations, expected, ["冲突", "7", "30"])
    assert chk["cited_expected_any"] is True
    assert d05 in chk["expected_hit"]
    assert chk["keyword_hit"] == ["冲突", "7", "30"]
    assert chk["semantic_review"] == "pending_manual"


def test_program_check_unverified_citation(tmp_path):
    store = _store(tmp_path)
    expected = _expected_evidence_ids(store, ["D01"])
    citations = {"cited": ["E9999"], "verified": [], "unverified": ["E9999"], "all_valid": False}
    chk = _program_check("回答 [E9999]", citations, expected, ["只读"])
    assert chk["cited_expected_any"] is False
    assert chk["all_verified"] is False
