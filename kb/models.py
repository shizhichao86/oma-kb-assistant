"""最小内部数据模型（SPEC 第 4 节）。

字段可合理扩展；ID 唯一；行号从 1 开始且包含末行；
未注明版本用 null，不视为适用于全部版本。
Claim 状态 supported/conflicted/unknown，未知不能作为已证实事实。
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ClaimStatus = Literal["supported", "conflicted", "unknown"]
ConflictStatus = Literal["open", "resolved"]


class Evidence(BaseModel):
    evidence_id: str
    source_id: str
    revision: str | None = None
    section: str
    start_line: int
    end_line: int
    quote: str

    def covers_line(self, line: int) -> bool:
        return self.start_line <= line <= self.end_line


class SourceDocument(BaseModel):
    source_id: str
    source_type: Literal["mdx", "md", "assessment"] = "mdx"
    title: str
    revision: str | None = None
    file_path: str
    repo_commit: str | None = None
    source_url: str | None = None
    content_hash: str
    raw_text: str
    # 便于检索的小节结构（heading, start_line, end_line）
    sections: list[dict[str, Any]] = Field(default_factory=list)

    def section_text(self, start_line: int, end_line: int) -> str:
        lines = self.raw_text.splitlines()
        # 行号从 1 开始
        return "\n".join(lines[start_line - 1 : end_line])


class Claim(BaseModel):
    claim_id: str
    text: str
    scope: dict[str, Any] = Field(default_factory=dict)
    # scope: {product_versions: [...], conditions: [...]}
    status: ClaimStatus = "unknown"
    evidence_ids: list[str] = Field(default_factory=list)


class TopicSection(BaseModel):
    heading: str
    claim_ids: list[str] = Field(default_factory=list)


class Topic(BaseModel):
    topic_id: str
    title: str
    aliases: list[str] = Field(default_factory=list)
    summary_claim_ids: list[str] = Field(default_factory=list)
    sections: list[TopicSection] = Field(default_factory=list)
    related_topic_ids: list[str] = Field(default_factory=list)


class Conflict(BaseModel):
    conflict_id: str
    claim_ids: list[str] = Field(default_factory=list)
    scope: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""
    status: ConflictStatus = "open"


class Coverage(BaseModel):
    source_count: int = 0
    evidence_count: int = 0
    claim_count: int = 0
    topic_count: int = 0
    conflict_count: int = 0
    skipped: list[str] = Field(default_factory=list)
    notes: str = ""


class Manifest(BaseModel):
    snapshot_id: str
    space: str
    sources: list[str] = Field(default_factory=list)
    model: str | None = None
    coverage: Coverage = Field(default_factory=Coverage)
    build_time: str = ""
    validation: dict[str, Any] = Field(default_factory=dict)
