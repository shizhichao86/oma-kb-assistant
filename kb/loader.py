"""文档接入（T03）：静态读取 MDX/MD，保留正文/标题/步骤/表格/代码/链接，
不执行 JSX/JS。按小节切分，记录真实行号，生成 SourceDocument + Evidence。

assessment 空间：从 assignment.md 原样拆出 D01–D06，题目/样题/rubric 不进入。
"""
from __future__ import annotations

import hashlib
import logging
import re
import subprocess
from pathlib import Path
from typing import Any

from .models import Evidence, SourceDocument

log = logging.getLogger("kb.loader")

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
FRONTMATTER_DELIM = "---"
QUOTE_LIMIT = 20000  # 原文摘录上限：放大到 2 万字，保证小节完整原文不截断（效果优先）


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _stable_eid(source_id: str, start_line: int, end_line: int, used: set[str]) -> str:
    """稳定的 evidence_id：基于 (source_id + 行号) 哈希派生，加文档不改变已有 ID。
    格式 E + 8 位数字（保持 E+数字，兼容 [E0001] 风格引用）。碰撞极低，命中则递增。"""
    n = int(hashlib.sha256(f"{source_id}:{start_line}:{end_line}".encode()).hexdigest()[:12], 16) % 100_000_000
    eid = f"E{n:08d}"
    while eid in used:
        n = (n + 1) % 100_000_000
        eid = f"E{n:08d}"
    used.add(eid)
    return eid


def _git_commit(repo_path: Path) -> str | None:
    try:
        out = subprocess.run(
            ["git", "-C", str(repo_path), "rev-parse", "--short", "HEAD"],
            capture_output=True, text=True, timeout=10, check=False,
        )
        if out.returncode == 0:
            return out.stdout.strip()
    except Exception as exc:  # noqa: BLE001
        log.warning("git commit 获取失败: %r", exc)
    return None


def _split_frontmatter(text: str) -> tuple[dict[str, str], list[str], int]:
    """返回 (frontmatter, body_lines, body_start_line_1based)。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != FRONTMATTER_DELIM:
        return {}, lines, 1
    fm: dict[str, str] = {}
    i = 1
    while i < len(lines) and lines[i].strip() != FRONTMATTER_DELIM:
        if ":" in lines[i]:
            k, _, v = lines[i].partition(":")
            fm[k.strip()] = v.strip().strip('"').strip("'")
        i += 1
    body_start = i + 1  # 跳过闭合 ---
    return fm, lines[body_start:], body_start + 1  # body_start 是 0-based 索引；+1 转行号


def _split_sections(body_lines: list[str], body_start_line: int) -> list[dict[str, Any]]:
    """按标题切分小节，记录每节 (heading, start_line, end_line)，避开代码围栏内的 #。"""
    sections: list[dict[str, Any]] = []
    in_code = False
    current: dict[str, Any] | None = None

    for idx, line in enumerate(body_lines):
        line_no = body_start_line + idx
        stripped = line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code = not in_code
            if current:
                current["_end"] = line_no
            continue
        m = HEADING_RE.match(line) if not in_code else None
        if m:
            if current is not None:
                current["end_line"] = line_no - 1
                sections.append(current)
            current = {"heading": m.group(2).strip(), "start_line": line_no, "end_line": line_no}
        else:
            if current is None:
                # 文件开头到第一个标题前的内容
                current = {"heading": "", "start_line": line_no, "end_line": line_no}
            else:
                current["end_line"] = line_no

    if current is not None:
        sections.append(current)
    return sections


def _make_evidence(
    eid: str, doc: SourceDocument, section: dict[str, Any], revision: str | None
) -> Evidence:
    body = doc.section_text(section["start_line"], section["end_line"])
    quote = body.strip()
    if len(quote) > QUOTE_LIMIT:
        quote = quote[:QUOTE_LIMIT] + "…"
    return Evidence(
        evidence_id=eid,
        source_id=doc.source_id,
        revision=revision,
        section=section["heading"] or "(无标题)",
        start_line=section["start_line"],
        end_line=section["end_line"],
        quote=quote,
    )


def load_mdx_file(
    path: Path,
    *,
    source_id: str,
    repo_commit: str | None,
    source_url: str,
    used: set[str],
) -> tuple[SourceDocument, list[Evidence]]:
    raw = path.read_text(encoding="utf-8")
    fm, body_lines, body_start = _split_frontmatter(raw)
    sections = _split_sections(body_lines, body_start)
    title = fm.get("title") or (sections[0]["heading"] if sections and sections[0]["heading"] else path.stem)

    doc = SourceDocument(
        source_id=source_id,
        source_type="mdx" if path.suffix == ".mdx" else "md",
        title=title,
        revision=repo_commit,
        file_path=str(path),
        repo_commit=repo_commit,
        source_url=source_url,
        content_hash=sha256(raw),
        raw_text=raw,
        sections=[{"heading": s["heading"], "start_line": s["start_line"], "end_line": s["end_line"]} for s in sections],
    )
    evidence: list[Evidence] = []
    for s in sections:
        eid = _stable_eid(source_id, s["start_line"], s["end_line"], used)
        evidence.append(_make_evidence(eid, doc, s, repo_commit))
    if not evidence:
        eid = _stable_eid(source_id, 1, len(raw.splitlines()), used)
        evidence.append(Evidence(evidence_id=eid, source_id=doc.source_id, revision=repo_commit, section="(全文)", start_line=1, end_line=len(raw.splitlines()), quote=raw[:QUOTE_LIMIT]))
    return doc, evidence


def load_mdx_dir(
    dir_path: Path,
    *,
    repo_commit: str | None = None,
    limit: int | None = None,
    include: list[str] | None = None,
    used: set[str] | None = None,
) -> tuple[list[SourceDocument], list[Evidence], list[str]]:
    used = used if used is not None else set()
    files = sorted(p for p in dir_path.rglob("*") if p.suffix in (".mdx", ".md") and p.is_file())
    if include:
        inc = [str(i) for i in include]
        files = [f for f in files if any(pat in str(f) or f.name == pat for pat in inc)]
    if limit:
        files = files[:limit]

    sources: list[SourceDocument] = []
    evidence: list[Evidence] = []
    skipped: list[str] = []
    for f in files:
        try:
            rel = f.relative_to(dir_path)
            source_id = f"oma-{rel.as_posix().replace('/', '-').replace('.mdx', '').replace('.md', '')}"
            doc, evs = load_mdx_file(
                f, source_id=source_id, repo_commit=repo_commit,
                source_url=f"docs/zh/{rel.as_posix()}", used=used,
            )
            sources.append(doc)
            evidence.extend(evs)
        except Exception as exc:  # noqa: BLE001
            skipped.append(f"{f}: {exc!r}")
            log.warning("跳过 %s: %r", f, exc)
    log.info("load_mdx_dir: %d 文件, %d 证据, 跳过 %d", len(sources), len(evidence), len(skipped))
    return sources, evidence, skipped


# ---- assessment：从 assignment.md 拆 D01–D06 ----
DOC_CELL_RE = re.compile(r"^(D\d{2})\s*《(.+?)》(?:\s*[／/]\s*(.+))?$")


def load_assignment(
    assignment_path: Path,
    *,
    used: set[str] | None = None,
) -> tuple[list[SourceDocument], list[Evidence]]:
    used = used if used is not None else set()
    text = assignment_path.read_text(encoding="utf-8")
    lines = text.splitlines()

    # 定位「开题材料」表格的数据行（跳过表头与分隔行）
    in_table = False
    started = False
    sources: list[SourceDocument] = []
    evidence: list[Evidence] = []

    for idx, line in enumerate(lines, start=1):
        s = line.strip()
        if not started:
            if "开题材料" in s:
                started = True
            continue
        if started and s.startswith("|"):
            in_table = True
            # 跳过表头/分隔行
            if re.match(r"^\|[\s\-|:]+\|$", s) or "文档与小节" in s:
                continue
            _parse_assessment_row(line, idx, used, assignment_path, sources, evidence)
            continue
        if in_table and not s.startswith("|"):
            # 表格结束
            break

    log.info("load_assignment: %d 篇 D 文档, %d 证据", len(sources), len(evidence))
    return sources, evidence


def _parse_assessment_row(
    line: str, line_no: int, used: set[str],
    assignment_path: Path,
    sources: list[SourceDocument], evidence: list[Evidence],
) -> None:
    content = line.strip().strip("|")
    parts = content.split(" | ", 1)
    if len(parts) != 2:
        return
    doc_cell, body = parts[0].strip(), parts[1].strip()
    m = DOC_CELL_RE.match(doc_cell)
    if not m:
        return
    doc_id, title, section = m.group(1), m.group(2), (m.group(3) or "").strip()
    raw = body
    doc = SourceDocument(
        source_id=doc_id,
        source_type="assessment",
        title=title,
        revision="assignment-v1",
        file_path=str(assignment_path),
        repo_commit=None,
        source_url=f"assignment.md#{doc_id}",
        content_hash=sha256(raw),
        raw_text=raw,
        sections=[{"heading": section or "(无标题)", "start_line": line_no, "end_line": line_no}],
    )
    sources.append(doc)
    eid = _stable_eid(doc_id, line_no, line_no, used)
    quote = raw if len(raw) <= QUOTE_LIMIT else raw[:QUOTE_LIMIT] + "…"
    evidence.append(Evidence(
        evidence_id=eid, source_id=doc_id, revision="assignment-v1",
        section=section or "(无标题)", start_line=line_no, end_line=line_no, quote=quote,
    ))


def load_source_tree(
    *,
    space: str,
    source: str,
    repo_path: Path | None = None,
    limit: int | None = None,
    include: list[str] | None = None,
) -> tuple[list[SourceDocument], list[Evidence], list[str]]:
    """统一入口：目录 → MDX 批量；assignment.md → D01–D06；单文件 → 单文档。"""
    used: set[str] = set()
    skipped: list[str] = []
    src = Path(source)
    if not src.is_absolute():
        base = repo_path or Path.cwd()
        src = (base / src) if not src.exists() else src.resolve()

    if src.is_dir():
        commit = _git_commit(repo_path) if repo_path else None
        sources, evidence, skipped = load_mdx_dir(src, repo_commit=commit, limit=limit, include=include, used=used)
        return sources, evidence, skipped

    if src.name == "assignment.md" or space == "assessment":
        sources, evidence = load_assignment(src, used=used)
        return sources, evidence, skipped

    # 单个 md/mdx
    commit = _git_commit(repo_path) if repo_path else None
    doc, evs = load_mdx_file(src.resolve(), source_id=src.stem, repo_commit=commit, source_url=src.name, used=used)
    return [doc], evs, skipped
