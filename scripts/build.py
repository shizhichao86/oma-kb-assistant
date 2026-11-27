"""构建知识库：加载原文 → 写入 raw/sources/staging evidence →（T04）编译发布快照。

T03 阶段：仅接入与持久化，不调用模型。
  python -m scripts.build --space oma-docs --source ../open-managed-agents/docs/zh --limit 8
  python -m scripts.build --space assessment --source assignment.md
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from kb.config import get_settings
from kb.loader import load_source_tree
from kb.logging_util import setup_logging
from kb.store import SpaceStore


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="构建知识库空间")
    ap.add_argument("--space", required=True)
    ap.add_argument("--source", required=True, help="目录、assignment.md 或单个 md/mdx")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--include", nargs="*", default=None, help="仅包含匹配的文件名/片段")
    ap.add_argument("--compile", dest="compile", action="store_true", default=False, help="加载后调用 LLM 编译（T04）")
    ap.add_argument("--force-reextract", action="store_true", default=False, help="忽略 Extract 缓存，全量重新提取")
    args = ap.parse_args(argv)

    setup_logging()
    settings = get_settings()
    repo_path = settings.repo_path_abs

    src = Path(args.source)
    if not src.is_absolute():
        # 优先相对仓库根（用于 docs/zh），否则相对项目根
        cand_repo = repo_path / args.source
        cand_proj = settings.project_root / args.source
        src = cand_repo if cand_repo.exists() else cand_proj
    src = src.resolve()

    print(f"[build] space={args.space} source={src} limit={args.limit} include={args.include}")
    t0 = time.monotonic()
    sources, evidence, skipped = load_source_tree(
        space=args.space, source=str(src), repo_path=repo_path,
        limit=args.limit, include=args.include,
    )
    if not sources:
        print("[build][failed] 未加载到任何文档", file=sys.stderr)
        return 2

    store = SpaceStore(args.space, settings.kb_root_abs)
    store.ensure_dirs()
    for doc in sources:
        store.write_raw(doc)
    store.write_sources(sources)
    store.write_staging_evidence(evidence)

    print(f"[build] 源文档={len(sources)} 证据={len(evidence)} 跳过={len(skipped)} 耗时={time.monotonic()-t0:.2f}s")
    print(f"[build] 来源样本: {[(s.source_id, s.title) for s in sources[:5]]}")
    if skipped:
        print(f"[build] 跳过: {skipped[:5]}", file=sys.stderr)
    print(f"[build] 写入: {store.root}")

    if args.compile:
        try:
            from kb.compiler import compile_space
            sid = compile_space(args.space, store, settings=settings, force_reextract=args.force_reextract)
            print(f"[build] 编译发布快照: {sid}")
        except Exception as exc:  # noqa: BLE001
            print(f"[build][compile][failed] {exc!r}", file=sys.stderr)
            return 3
    else:
        print("[build] 编译跳过（--compile 启用，T04）")

    return 0


if __name__ == "__main__":
    sys.exit(main())
