"""引用核查：答案中的 [Exxxx] 必须出现在本轮工具返回中，且可回到原文。"""
from __future__ import annotations

import re
from typing import Any

CITATION_RE = re.compile(r"\[(E\d{4,})\]")
EVID_RE = re.compile(r"E\d{4,}")


def extract_citations(answer: str) -> list[str]:
    return sorted(set(CITATION_RE.findall(answer)))


def verify_citations(answer: str, tool_outputs: list[str]) -> dict[str, Any]:
    cited = extract_citations(answer)
    seen: set[str] = set()
    for out in tool_outputs:
        seen.update(EVID_RE.findall(out))
    return {
        "cited": cited,
        "verified": [c for c in cited if c in seen],
        "unverified": [c for c in cited if c not in seen],
        "all_valid": all(c in seen for c in cited),
    }
