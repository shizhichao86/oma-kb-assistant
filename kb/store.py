"""数据存储层：管理 data/<space>/ 下的原文、来源、暂存与快照布局。

布局（SPEC 第 5 节）：
  data/<space>/raw/<source_id>/r1.<ext>   原文副本
  sources.json                            来源清单（不含 raw_text）
  staging/evidence.json                   Loader 产出的证据（编译前）
  current.json                            当前有效快照指针
  snapshots/<id>/{manifest,claims,evidence,conflicts}.json + wiki/
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import Evidence, SourceDocument


def _ext(source_type: str) -> str:
    return {"mdx": "mdx", "md": "md", "assessment": "md"}.get(source_type, "md")


class SpaceStore:
    def __init__(self, space: str, kb_root: Path):
        self.space = space
        self.root = kb_root / space

    @property
    def raw_root(self) -> Path:
        return self.root / "raw"

    @property
    def staging_dir(self) -> Path:
        return self.root / "staging"

    @property
    def snapshots_root(self) -> Path:
        return self.root / "snapshots"

    def ensure_dirs(self) -> None:
        for p in (self.raw_root, self.staging_dir, self.snapshots_root):
            p.mkdir(parents=True, exist_ok=True)

    # ---- 原文 ----
    def raw_path(self, source_id: str, source_type: str) -> Path:
        return self.raw_root / source_id / f"r1.{_ext(source_type)}"

    def write_raw(self, doc: SourceDocument) -> Path:
        p = self.raw_path(doc.source_id, doc.source_type)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(doc.raw_text, encoding="utf-8")
        return p

    def read_raw(self, source_id: str, source_type: str = "md") -> str:
        return self.raw_path(source_id, source_type).read_text(encoding="utf-8")

    # ---- sources.json ----
    @property
    def sources_path(self) -> Path:
        return self.root / "sources.json"

    def write_sources(self, sources: list[SourceDocument]) -> None:
        self.ensure_dirs()
        data = [s.model_dump(exclude={"raw_text"}) for s in sources]
        self.sources_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def read_sources(self) -> list[dict[str, Any]]:
        if not self.sources_path.exists():
            return []
        return json.loads(self.sources_path.read_text(encoding="utf-8"))

    def read_source(self, source_id: str) -> dict[str, Any] | None:
        for s in self.read_sources():
            if s["source_id"] == source_id:
                return s
        return None

    def read_source_with_raw(self, source_id: str) -> dict[str, Any] | None:
        s = self.read_source(source_id)
        if s is None:
            return None
        try:
            s["raw_text"] = self.read_raw(source_id, s.get("source_type", "md"))
        except FileNotFoundError:
            s["raw_text"] = ""
        return s

    # ---- 暂存证据 ----
    @property
    def staging_evidence_path(self) -> Path:
        return self.staging_dir / "evidence.json"

    # ---- Extract 缓存（增量：按 source_id + content_hash+model+prompt_version 复用）----
    @property
    def cache_root(self) -> Path:
        return self.root / "cache"

    def cache_path(self, source_id: str, key: str) -> Path:
        # source_id 可能含 / 等，取安全子目录名
        safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in source_id)
        return self.cache_root / safe / f"{key}.json"

    def read_cache(self, source_id: str, key: str) -> list[dict[str, Any]] | None:
        p = self.cache_path(source_id, key)
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            return data.get("claims")
        except Exception:  # noqa: BLE001
            return None

    def write_cache(self, source_id: str, key: str, claims: list[dict[str, Any]]) -> None:
        p = self.cache_path(source_id, key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"key": key, "claims": claims}, ensure_ascii=False, indent=2), encoding="utf-8")

    def write_staging_evidence(self, evidence: list[Evidence]) -> None:
        self.ensure_dirs()
        data = [e.model_dump() for e in evidence]
        self.staging_evidence_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def read_staging_evidence(self) -> list[Evidence]:
        if not self.staging_evidence_path.exists():
            return []
        return [Evidence(**d) for d in json.loads(self.staging_evidence_path.read_text(encoding="utf-8"))]

    # ---- current 指针 ----
    @property
    def current_path(self) -> Path:
        return self.root / "current.json"

    def read_current(self) -> str | None:
        if not self.current_path.exists():
            return None
        data = json.loads(self.current_path.read_text(encoding="utf-8"))
        return data.get("snapshot_id")

    def set_current(self, snapshot_id: str) -> None:
        self.current_path.write_text(json.dumps({"snapshot_id": snapshot_id}, ensure_ascii=False), encoding="utf-8")

    def current_snapshot_dir(self) -> Path | None:
        sid = self.read_current()
        if not sid:
            return None
        d = self.snapshots_root / sid
        return d if d.exists() else None

    # ---- 快照发布 ----
    def snapshot_dir(self, snapshot_id: str) -> Path:
        return self.snapshots_root / snapshot_id

    def publish_snapshot(
        self,
        snapshot_id: str,
        *,
        manifest: dict[str, Any],
        claims: list[dict[str, Any]],
        evidence: list[dict[str, Any]],
        conflicts: list[dict[str, Any]],
        topics: list[dict[str, Any]],
        wiki_files: dict[str, str],
    ) -> Path:
        d = self.snapshot_dir(snapshot_id)
        (d / "wiki" / "topics").mkdir(parents=True, exist_ok=True)
        (d / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "claims.json").write_text(json.dumps(claims, ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "evidence.json").write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "conflicts.json").write_text(json.dumps(conflicts, ensure_ascii=False, indent=2), encoding="utf-8")
        (d / "topics.json").write_text(json.dumps(topics, ensure_ascii=False, indent=2), encoding="utf-8")
        for rel, content in wiki_files.items():
            p = d / "wiki" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        self.set_current(snapshot_id)
        return d

    def read_evidence(self) -> list[Evidence]:
        d = self.current_snapshot_dir()
        if d is None or not (d / "evidence.json").exists():
            return []
        return [Evidence(**x) for x in json.loads((d / "evidence.json").read_text(encoding="utf-8"))]

    def read_claims(self) -> list[dict[str, Any]]:
        d = self.current_snapshot_dir()
        if d is None or not (d / "claims.json").exists():
            return []
        return json.loads((d / "claims.json").read_text(encoding="utf-8"))

    def read_topics(self) -> list[dict[str, Any]]:
        d = self.current_snapshot_dir()
        if d is None or not (d / "topics.json").exists():
            return []
        return json.loads((d / "topics.json").read_text(encoding="utf-8"))

    def read_topic(self, topic_id: str) -> dict[str, Any] | None:
        for t in self.read_topics():
            if t["topic_id"] == topic_id:
                return t
        return None

    def read_wiki_file(self, rel: str) -> str | None:
        d = self.current_snapshot_dir()
        if d is None:
            return None
        p = d / "wiki" / rel
        return p.read_text(encoding="utf-8") if p.exists() else None
