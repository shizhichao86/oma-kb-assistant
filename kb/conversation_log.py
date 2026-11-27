"""对话日志/会话存档：把每轮问答（含工具轨迹、引用、原文脚注）存成本地 JSON。

一份对话 = 一个文件 data/logs/conversations/<space>_<conv_id>.json。
既是 debug 日志（含工具轨迹），也是会话存档（对话记录）。不依赖数据库。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


def _dir(kb_root: Path) -> Path:
    d = Path(kb_root) / "logs" / "conversations"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _path(space: str, kb_root: Path, conv_id: str) -> Path:
    return _dir(kb_root) / f"{space}_{conv_id}.json"


def start(space: str, kb_root: Path, meta: dict[str, Any]) -> str:
    """开新对话，返回 conv_id（时间戳）。写入元信息 + 空 turns。"""
    conv_id = time.strftime("%Y%m%d_%H%M%S")
    data = {
        "conversation_id": conv_id,
        "space": space,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        **meta,
        "turns": [],
    }
    _path(space, kb_root, conv_id).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return conv_id


def append(space: str, kb_root: Path, conv_id: str, turn: dict[str, Any]) -> None:
    """追加一轮（question/answer/tool_trace/citations/footnotes/elapsed/timestamp）。"""
    p = _path(space, kb_root, conv_id)
    if not p.exists():
        return
    data = json.loads(p.read_text(encoding="utf-8"))
    turn = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"), **turn}
    data["turns"].append(turn)
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
