# -*- coding: utf-8 -*-
"""原子写入 JSON 的通用工具。

同目录临时文件 + flush + fsync + os.replace，保证读取方永远看到完整的 JSON，
不会读到写了一半的内容。server.py 与 web_tool_bridge.py 共用。
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def atomic_write_json(path: Path | str, obj: Any, prefix: str = ".tmp_", indent: int | None = 2) -> None:
    """把 obj 以 UTF-8 JSON 原子写入 path（父目录不存在时自动创建）。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(target.parent), prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            if indent is None:
                json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
            else:
                json.dump(obj, f, ensure_ascii=False, indent=indent)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def atomic_write_jsonl(path: Path | str, records: list[dict], prefix: str = ".jsonl_") -> None:
    """把字典列表以紧凑 UTF-8 JSONL（每行一条 JSON）原子写入 path。"""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(target.parent), prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            for item in records:
                f.write(json.dumps(item, ensure_ascii=False, separators=(",", ":")) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
