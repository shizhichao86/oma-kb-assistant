"""KnowledgeService：只读知识检索，CLI/Web/Agent 共享。

白名单工具：read_index / read_topic / read_source（search_wiki 为 P1）。
空间与快照由应用绑定，模型不得自行选择文件路径或其他空间。
参数校验、输出限制、拒绝路径穿越；按需返回，不静默截断关键信息。
"""
from __future__ import annotations

import re
from typing import Any

from .models import Claim, Evidence, Topic
from .store import SpaceStore

MAX_OUTPUT_CHARS = 20000
_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


class KnowledgeService:
    def __init__(self, store: SpaceStore, *, max_output_chars: int = MAX_OUTPUT_CHARS):
        self.store = store
        self.max_output_chars = max_output_chars
        self._claims: list[Claim] | None = None
        self._topics: list[Topic] | None = None
        self._evidence: list[Evidence] | None = None

    # ---- 加载当前快照 ----
    def _load(self) -> bool:
        if self.store.current_snapshot_dir() is None:
            return False
        if self._claims is None:
            self._claims = [Claim(**c) for c in self.store.read_claims()]
            self._topics = [Topic(**t) for t in self.store.read_topics()]
            self._evidence = self.store.read_evidence()
        return True

    def has_snapshot(self) -> bool:
        return self._load()

    def _ev_by_id(self) -> dict[str, Evidence]:
        self._load()
        return {e.evidence_id: e for e in (self._evidence or [])}

    def _claim_by_id(self) -> dict[str, Claim]:
        self._load()
        return {c.claim_id: c for c in (self._claims or [])}

    def _cap(self, text: str) -> str:
        if len(text) > self.max_output_chars:
            return text[: self.max_output_chars] + f"\n…[已截断，原始 {len(text)} 字符]"
        return text

    # ---- 工具 ----
    def read_index(self) -> str:
        if not self._load():
            return "[错误：当前空间无有效知识快照，请先运行 build --compile]"
        topics = self._topics or []
        ev = self._evidence or []
        claims = self._claims or []
        conflicts = self._read_conflicts()
        lines = [f"主题索引（快照 {self.store.read_current()}，{len(topics)} 主题 / {len(claims)} 事实 / {len(ev)} 证据 / {len(conflicts)} 冲突）"]
        for t in topics:
            aliases = f" 别名:{','.join(t.aliases)}" if t.aliases else ""
            related = f" 关联:{','.join(t.related_topic_ids)}" if t.related_topic_ids else ""
            n_claims = len(t.summary_claim_ids) + sum(len(s.claim_ids) for s in t.sections)
            lines.append(f"- {t.topic_id} {t.title}{aliases} 事实={n_claims}{related}")
        return self._cap("\n".join(lines))

    def read_topic(self, topic_id: str, section: str | None = None) -> str:
        if not self._load():
            return "[错误：无有效快照]"
        if not _ID_RE.match(topic_id or ""):
            return "[错误：topic_id 非法]"
        t = next((x for x in (self._topics or []) if x.topic_id == topic_id), None)
        if t is None:
            return f"[错误：未找到主题 {topic_id}，请用 read_index 查看]"
        cb = self._claim_by_id()
        ev = self._ev_by_id()
        lines = [f"主题 {t.topic_id}：{t.title}"]
        if t.aliases:
            lines.append(f"别名：{', '.join(t.aliases)}")
        if t.related_topic_ids:
            lines.append(f"关联主题：{', '.join(t.related_topic_ids)}")
        lines.append("\n## 摘要")
        for cid in t.summary_claim_ids:
            lines.append(_render_claim(cb.get(cid), ev))
        for sec in t.sections:
            if section and sec.heading != section:
                continue
            lines.append(f"\n## {sec.heading}")
            for cid in sec.claim_ids:
                lines.append(_render_claim(cb.get(cid), ev))
        return self._cap("\n".join(lines))

    def read_source(self, evidence_id: str) -> str:
        if not self._load():
            return "[错误：无有效快照]"
        if not re.match(r"^E\d{4,}$", evidence_id or ""):
            return "[错误：evidence_id 非法，应为 E0001 形式]"
        ev = self._ev_by_id().get(evidence_id)
        if ev is None:
            return f"[错误：未找到证据 {evidence_id}]"
        src = self.store.read_source(ev.source_id)
        if src is None:
            return f"[错误：证据 {evidence_id} 指向的来源 {ev.source_id} 不存在]"
        lines = [
            f"证据 {evidence_id}",
            f"来源：{ev.source_id}《{src.get('title','')}》修订={ev.revision or src.get('revision')}",
            f"小节：{ev.section}",
            f"原文位置：{src.get('source_url','')} 行 {ev.start_line}-{ev.end_line}",
            f"摘录：{ev.quote}",
        ]
        return self._cap("\n".join(lines))

    def footnotes_for(self, answer: str) -> tuple[str, list[dict[str, Any]]]:
        """把答案里的 [Exxxx] 转成顺序脚注 [1][2]…，并返回脚注详情（文档名/小节/行号/原文摘录）。
        哈希 E-ID 不暴露给用户；未找到出处的标 found=False。"""
        from .citations import CITATION_RE
        if not self._load():
            return answer or "", []
        eids_in_order: list[str] = []
        seen: set[str] = set()
        for m in CITATION_RE.finditer(answer or ""):
            eid = m.group(1)
            if eid not in seen:
                seen.add(eid)
                eids_in_order.append(eid)
        eid_to_n = {eid: i + 1 for i, eid in enumerate(eids_in_order)}
        # 正文里用可点击小上标：href 原生锚点 + data-ref 供 JS 跳转
        display = CITATION_RE.sub(
            lambda m: f'<a href="#ref-{eid_to_n[m.group(1)]}" class="cite-sup" data-ref="{eid_to_n[m.group(1)]}">{eid_to_n[m.group(1)]}</a>',
            answer or "",
        )
        ev_by_id = self._ev_by_id()
        footnotes: list[dict[str, Any]] = []
        for eid in eids_in_order:
            ev = ev_by_id.get(eid)
            if ev:
                src = self.store.read_source(ev.source_id) or {}
                footnotes.append({
                    "n": eid_to_n[eid], "title": src.get("title", ""), "section": ev.section,
                    "lines": f"{ev.start_line}-{ev.end_line}", "source_url": src.get("source_url", ""),
                    "quote": ev.quote, "found": True,
                })
            else:
                footnotes.append({"n": eid_to_n[eid], "found": False})
        return display, footnotes

    def search_wiki(self, query: str) -> str:
        """P1：关键词检索匹配主题与摘要。简易子串匹配。"""
        if not self._load():
            return "[错误：无有效快照]"
        q = (query or "").strip().lower()
        if not q:
            return "[错误：查询为空]"
        cb = self._claim_by_id()
        hits: list[str] = []
        for t in self._topics or []:
            blob = (t.title + " " + " ".join(t.aliases)).lower()
            matched_claims = []
            for cid in t.summary_claim_ids + [x for s in t.sections for x in s.claim_ids]:
                c = cb.get(cid)
                if c and q in c.text.lower():
                    matched_claims.append(cid)
            if q in blob or matched_claims:
                hits.append(f"- {t.topic_id} {t.title}（匹配事实 {len(matched_claims)}）")
        if not hits:
            return f"[未匹配到含「{query}」的主题]"
        return self._cap("匹配主题：\n" + "\n".join(hits))

    def retrieve_for_question(self, question: str, max_topics: int = 6) -> str:
        """Python 侧固定阶段检索：按问题关键词选相关主题，返回其正文（含 [Exxxx] 引用）。
        无命中时回退全部主题（小知识库）。供「Python 检索 + LLM 回答」的嵌入模式使用。"""
        if not self._load():
            return "[错误：无有效快照]"
        cb = self._claim_by_id()
        tokens = _tokenize(question)
        scored: list[tuple[int, Any]] = []
        for t in self._topics or []:
            blob = (t.title + " " + " ".join(t.aliases)).lower()
            tclaim_ids = t.summary_claim_ids + [x for s in t.sections for x in s.claim_ids]
            score = sum(1 for cid in tclaim_ids if (c := cb.get(cid)) and any(k in c.text.lower() for k in tokens))
            if any(k in blob for k in tokens):
                score += 1
            scored.append((score, t))
        scored.sort(key=lambda x: -x[0])
        relevant = [t for s, t in scored if s > 0][:max_topics]
        if not relevant:
            relevant = list(self._topics or [])[:max_topics]
        parts = [self.read_topic(t.topic_id) for t in relevant]
        return self._cap("\n\n".join(parts))

    def _read_conflicts(self) -> list[dict[str, Any]]:
        d = self.store.current_snapshot_dir()
        if d is None or not (d / "conflicts.json").exists():
            return []
        import json
        return json.loads((d / "conflicts.json").read_text(encoding="utf-8"))

    # ---- 工具注册辅助 ----
    def tool_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "custom",
                "name": "read_index",
                "description": "读取当前知识空间的主题索引，返回主题 ID、标题、别名、事实数与关联主题。无参数。回答前先调用此工具了解可用主题。",
                "input_schema": {"type": "object", "properties": {}, "required": []},
            },
            {
                "type": "custom",
                "name": "read_topic",
                "description": "按 topic_id 读取主题正文、事实（含状态与版本）、证据 ID 与关联主题。可选 section 仅返回某小节。topic_id 形如 T01。",
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "topic_id": {"type": "string", "description": "主题 ID，如 T01"},
                        "section": {"type": "string", "description": "可选，仅返回该小节"},
                    },
                    "required": ["topic_id"],
                },
            },
            {
                "type": "custom",
                "name": "read_source",
                "description": "按 evidence_id 回查原文出处：标题、修订、小节、起止行号与摘录。evidence_id 形如 E0001。用于核验引用。",
                "input_schema": {
                    "type": "object",
                    "properties": {"evidence_id": {"type": "string", "description": "证据 ID，如 E0001"}},
                    "required": ["evidence_id"],
                },
            },
            {
                "type": "custom",
                "name": "search_wiki",
                "description": "按关键词检索匹配的主题（标题/别名/事实文本命中）。返回主题 ID 与标题及匹配事实数。主题多时用此工具直达相关主题，再 read_topic 详读。query 为中文或英文关键词。",
                "input_schema": {
                    "type": "object",
                    "properties": {"query": {"type": "string", "description": "关键词，如「会话」「下载」「认证」"}},
                    "required": ["query"],
                },
            },
        ]

    def agent_tools(self) -> list[dict[str, Any]]:
        """供 Agent 创建使用：toolset 框架（内置工具全关）+ 自定义只读工具。
        OMA 要求带 agent_toolset_20260401 条目才会把 custom 工具呈现给模型。"""
        return [
            {"type": "agent_toolset_20260401", "default_config": {"enabled": False}},
            *self.tool_schemas(),
        ]

    def as_dispatcher(self) -> Any:
        from .tool_dispatcher import ToolDispatcher
        d = ToolDispatcher()
        d.register("read_index", lambda inp: self.read_index(), description="主题索引", input_schema={"type": "object", "properties": {}, "required": []})
        d.register("read_topic", lambda inp: self.read_topic(inp.get("topic_id", ""), inp.get("section")), description="主题正文", input_schema={"type": "object", "properties": {"topic_id": {"type": "string"}, "section": {"type": "string"}}, "required": ["topic_id"]})
        d.register("read_source", lambda inp: self.read_source(inp.get("evidence_id", "")), description="原文出处", input_schema={"type": "object", "properties": {"evidence_id": {"type": "string"}}, "required": ["evidence_id"]})
        d.register("search_wiki", lambda inp: self.search_wiki(inp.get("query", "")), description="关键词检索主题", input_schema={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]})
        return d


def _tokenize(question: str) -> list[str]:
    """简易中文分词：按标点/空白切，保留长度≥2 的片段；另取单字候选用于主题命中。"""
    import re
    raw = re.split(r"[，。？！、,\.\?\!\s；;：:（）()\[\]「」“”\"']+", (question or "").lower())
    toks = [t for t in raw if len(t) >= 2]
    return toks or [question.lower()]


def _render_claim(c: Claim | None, ev: dict[str, Evidence]) -> str:
    if c is None:
        return "- _(缺失事实)_"
    vs = c.scope.get("product_versions", [])
    ver = f"（版本：{','.join(vs)}）" if vs else ""
    refs = ", ".join(f"[{eid}]" for eid in c.evidence_ids) or "_(无引用)_"
    return f"- {c.claim_id} [{c.status}]{ver} {c.text} 证据：{refs}"
