"""compiler 单测：FakeModelClient 驱动完整编译管线，验证 claims/conflicts/topics/
快照发布与校验，不依赖真实凭据。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from kb.compiler import compile_space
from kb.config import Settings
from kb.loader import load_assignment
from kb.store import SpaceStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSIGNMENT = PROJECT_ROOT / "assignment.md"

# 每篇 D 文档对应的示范 claim 文本（含版本/数值线索，用于冲突与主题归并）
CLAIMS_BY_DOC = {
    "D01": "用户上传文件作为只读副本，助手不覆盖原始上传件；修改后的文件需另存至会话输出目录才会进入可下载列表。",
    "D02": "blob: 地址仅用于当前浏览器已取得的文件内容，贴进他人浏览器无法交付；需先下载报告再通过附件渠道发送。",
    "D03": "在 V1，打开原会话进入「文件」，按文件名找到报告并选择「下载」。",
    "D04": "在 V2，生成文件入口从「文件」移到原会话的「工作成果」；进入「工作成果」选中报告点击「下载」。",
    "D05": "标准工作区中的会话报告，服务台告知用户可保留 7 天。",
    "D06": "标准工作区中的会话报告，服务台告知用户可保留 30 天。",
}
VERSIONS_BY_DOC = {"D03": ["V1"], "D04": ["V2"]}


class FakeModelClient:
    def __init__(self):
        self.calls: list[str] = []

    def complete(self, *, system: str, user: str, schema: dict[str, Any], max_tokens: int = 4096) -> dict[str, Any]:
        self.calls.append(system[:6])
        if "抽取" in system:
            return self._extract(user)
        if "复核" in system:
            return self._analyze(user)
        if "组织" in system:
            return self._organize(user)
        return {}

    def _extract(self, user: str) -> dict[str, Any]:
        ev_ids = re.findall(r"E\d{4,}", user)
        m = re.search(r"文档：(D\d{2})", user)
        doc = m.group(1) if m else "D01"
        text = CLAIMS_BY_DOC.get(doc, f"{doc} 的说明。")
        claim = {
            "text": text,
            "product_versions": VERSIONS_BY_DOC.get(doc, []),
            "conditions": [],
            "evidence_ids": ev_ids[:1],
            "status": "supported",
        }
        return {"claims": [claim]}

    def _analyze(self, user: str) -> dict[str, Any]:
        # 找到含「7 天」「30 天」的 claim_id
        ids_7 = re.findall(r"(C\d{4}) \[.*?\][^\n]*7 天", user)
        ids_30 = re.findall(r"(C\d{4}) \[.*?\][^\n]*30 天", user)
        conflicts = []
        if ids_7 and ids_30:
            conflicts.append({
                "claim_ids": [ids_7[0], ids_30[0]],
                "reason": "两份服务台答复对标准工作区报告保留期给出 7 天与 30 天两个不同数值，且均无版本/生效日期/工单编号。",
                "scope": {"topic": "报告保留期"},
            })
        return {"conflicts": conflicts, "unknown_updates": []}

    def _organize(self, user: str) -> dict[str, Any]:
        # 按 claim 文本关键词分组
        download = re.findall(r"(C\d{4}) \[.*?\][^\n]*(?:文件|工作成果|下载|blob)", user)
        io = re.findall(r"(C\d{4}) \[.*?\][^\n]*(?:只读|输出目录|上传|另存)", user)
        retention = re.findall(r"(C\d{4}) \[.*?\][^\n]*(?:7 天|30 天|保留)", user)
        topics = []
        if io:
            topics.append({"title": "文件输入与输出", "aliases": ["上传文件"], "summary_claim_ids": io[:1], "sections": [{"heading": "要点", "claim_ids": io}], "related_titles": ["报告下载"] if download else []})
        if download:
            topics.append({"title": "报告下载", "aliases": ["下载报告"], "summary_claim_ids": download[:1], "sections": [{"heading": "按版本", "claim_ids": download}], "related_titles": ["文件输入与输出"] if io else []})
        if retention:
            topics.append({"title": "报告保留期", "aliases": [], "summary_claim_ids": retention[:1], "sections": [{"heading": "冲突", "claim_ids": retention}], "related_titles": []})
        return {"topics": topics}


def _build_assessment_store(tmp_path: Path) -> SpaceStore:
    sources, evidence = load_assignment(ASSIGNMENT)
    store = SpaceStore("assessment", tmp_path)
    store.ensure_dirs()
    for doc in sources:
        store.write_raw(doc)
    store.write_sources(sources)
    store.write_staging_evidence(evidence)
    return store


def test_compile_assessment_pipeline(tmp_path):
    store = _build_assessment_store(tmp_path)
    fake = FakeModelClient()
    settings = Settings(oma_model_id="fake/model")
    sid = compile_space("assessment", store, fake, settings=settings)

    assert sid.startswith("KB-")
    assert store.read_current() == sid
    # 三阶段都被调用
    assert fake.calls.count("你是产品知识") == 6  # 6 篇 D 文档
    assert fake.calls.count("你是知识复核") == 1
    assert fake.calls.count("你是知识组织") == 1

    claims = store.read_claims()
    assert len(claims) == 6
    claim_ids = {c["claim_id"] for c in claims}
    # D05/D06 保留期冲突被识别，相关 claim 标 conflicted
    retention = [c for c in claims if "7 天" in c["text"] or "30 天" in c["text"]]
    assert len(retention) == 2
    assert all(c["status"] == "conflicted" for c in retention)

    # 主题存在且引用合法
    d = store.current_snapshot_dir()
    assert d is not None
    import json
    manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["coverage"]["claim_count"] == 6
    assert manifest["coverage"]["conflict_count"] >= 1
    assert manifest["validation"]["ok"] is True

    index = store.read_wiki_file("_index.md")
    assert index and "报告保留期" in index and "报告下载" in index


def test_compile_validation_flags_bad_refs(tmp_path):
    store = _build_assessment_store(tmp_path)

    class BadClient(FakeModelClient):
        def _extract(self, user):
            return {"claims": [{"text": "一条足够长度的事实陈述用于测试", "evidence_ids": ["E9999"], "status": "supported"}]}

    sid = compile_space("assessment", store, BadClient(), settings=Settings(oma_model_id="fake"))
    d = store.current_snapshot_dir()
    import json
    manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    # 无效证据引用应被记录（claim 的 evidence_ids 被过滤为空，status 转 unknown）
    claims = json.loads((d / "claims.json").read_text(encoding="utf-8"))
    assert all(c["evidence_ids"] == [] for c in claims)
    assert all(c["status"] == "unknown" for c in claims)
