"""Loader 单测：小节切分、行号、代码围栏、assessment D01–D06 拆分与隔离。"""
from __future__ import annotations

from pathlib import Path

from kb.loader import load_assignment, load_mdx_file, load_mdx_dir, sha256
from kb.models import SourceDocument
from kb.store import SpaceStore

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSIGNMENT = PROJECT_ROOT / "assignment.md"


def test_mdx_sections_lines_and_hash(tmp_path):
    f = tmp_path / "t.mdx"
    f.write_text(
        '---\ntitle: "测试"\n---\n'
        "# 主标题\n\n引言段落。\n\n"
        "## 步骤一\n\n做 A。\n\n"
        "```python\n# 这不是标题\nx = 1\n```\n\n"
        "## 步骤二\n\n做 B。\n",
        encoding="utf-8",
    )
    doc, evs = load_mdx_file(f, source_id="t", repo_commit="abc1234", source_url="t.mdx", used=set())
    assert doc.title == "测试"
    assert doc.repo_commit == "abc1234"
    assert doc.content_hash == sha256(f.read_text(encoding="utf-8"))
    headings = [e.section for e in evs]
    assert "主标题" in headings and "步骤一" in headings and "步骤二" in headings
    # 代码围栏内的 # 不应成为小节
    assert "这不是标题" not in headings
    # 行号单调
    lines = [(e.start_line, e.end_line) for e in evs]
    assert all(s <= e for s, e in lines)
    assert all(lines[i][1] <= lines[i + 1][0] for i in range(len(lines) - 1))
    # evidence 可回到原文
    assert "做 A。" in doc.section_text(*lines[headings.index("步骤一")])


def test_mdx_dir_loads_multiple(tmp_path):
    d = tmp_path / "docs"
    (d / "a.mdx").parent.mkdir(parents=True)
    (d / "a.mdx").write_text("# A\n\n正文 a。\n", encoding="utf-8")
    (d / "b.md").write_text("## B\n\n正文 b。\n", encoding="utf-8")
    sources, evidence, skipped = load_mdx_dir(d, repo_commit="c1")
    assert len(sources) == 2
    assert len(skipped) == 0
    ids = {s.source_id for s in sources}
    assert any("a" in i for i in ids) and any("b" in i for i in ids)


def test_assessment_d01_to_d06():
    assert ASSIGNMENT.exists(), "assignment.md 不存在"
    sources, evidence = load_assignment(ASSIGNMENT)
    ids = [s.source_id for s in sources]
    assert ids == ["D01", "D02", "D03", "D04", "D05", "D06"]
    d01 = sources[0]
    assert d01.title == "会话文件指南"
    assert d01.sections[0]["heading"] == "输入与输出"
    assert "只读副本" in d01.raw_text
    # 行号落在 assignment.md 真实行
    assert d01.sections[0]["start_line"] > 0
    # 每篇一个证据
    assert len(evidence) == 6
    assert all(e.start_line == e.end_line for e in evidence)


def test_assessment_questions_not_leaked():
    sources, evidence = load_assignment(ASSIGNMENT)
    all_text = "\n".join(s.raw_text for s in sources)
    # 样题与 rubric 不得进入
    assert "P01" not in all_text and "P08" not in all_text
    assert "验收检查点" not in all_text
    assert "保留 7 天" in all_text and "保留 30 天" in all_text  # D05/D06


def test_assessment_conflict_pair_present():
    sources, _ = load_assignment(ASSIGNMENT)
    by_id = {s.source_id: s for s in sources}
    assert "7 天" in by_id["D05"].raw_text
    assert "30 天" in by_id["D06"].raw_text


def test_space_isolation(tmp_path):
    s1 = SpaceStore("oma-docs", tmp_path)
    s2 = SpaceStore("assessment", tmp_path)
    s1.ensure_dirs()
    s2.ensure_dirs()
    assert s1.root != s2.root
    assert s1.sources_path != s2.sources_path
    s1.write_sources([SourceDocument(source_id="x", title="X", file_path="x", content_hash="h", raw_text="t")])
    assert s1.read_sources() and not s2.read_sources()
