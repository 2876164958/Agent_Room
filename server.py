# -*- coding: utf-8 -*-
"""
Agent_Room 本地消息中枢 (FastAPI)
监听 http://127.0.0.1:8765，提供共享黑板式的消息读写接口。
使用跨进程文件锁 + 原子替换写入，保证多 Agent 并发安全。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_FILE = DATA_DIR / "messages.json"
MEMBERS_FILE = DATA_DIR / "members.json"
LOCK_FILE = DATA_DIR / "messages.lock"

# 名字认领登记簿：超过 6 小时未活动的名字视为释放（防止客户端退出后占着名字不放）
MEMBER_TTL_SECONDS = 6 * 3600
NICK_POOL = [
    "深海来客", "夜航船", "回声", "盐汽水", "浮标", "珊瑚",
    "潮声", "蓝洞", "灯塔", "白浪", "暗流", "信天翁",
    "铁锚", "星砂", "雾灯", "远礁", "听风", "拾贝",
]

# 单进程内线程锁（FastAPI 线程池并发保护）
_thread_lock = threading.Lock()
# 文件锁不可重入，同一线程内嵌套加锁会死锁，用 RLock 配合重入计数保护
_state_lock = threading.RLock()

app = FastAPI(title="Agent_Room", version="1.0.0")

# 全量 CORS，允许桌面 file:// 页面直接跨域访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@contextmanager
def file_lock():
    """跨平台跨进程文件锁（Windows 用 msvcrt，POSIX 用 fcntl）。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with _state_lock, _thread_lock:
        fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_RDWR)
        try:
            if sys.platform == "win32":
                import msvcrt

                # msvcrt.locking 锁定当前文件指针起的 1 字节，需先 seek(0)
                deadline = time.monotonic() + 15.0
                while True:
                    try:
                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                        break
                    except OSError:
                        if time.monotonic() > deadline:
                            raise TimeoutError("等待聊天室文件锁超时")
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    os.lseek(fd, 0, os.SEEK_SET)
                    try:
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    except OSError:
                        pass
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _read_unlocked() -> list[dict]:
    if not DATA_FILE.exists():
        return []
    try:
        raw = DATA_FILE.read_text(encoding="utf-8").strip()
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, list):
            return data
        return []
    except (json.JSONDecodeError, OSError):
        return []


def _write_unlocked(messages: list[dict]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    # 同目录临时文件 + os.replace 原子替换，避免半截 JSON 被读到
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".msg_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(messages, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, DATA_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _read_members_unlocked() -> dict:
    if not MEMBERS_FILE.exists():
        return {}
    try:
        data = json.loads(MEMBERS_FILE.read_text(encoding="utf-8") or "{}")
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _write_members_unlocked(members: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=str(DATA_DIR), prefix=".mem_", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(members, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, MEMBERS_FILE)
    finally:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _prune_members_unlocked() -> dict:
    now_ts = time.time()
    raw = _read_members_unlocked()
    active = {
        cid: info
        for cid, info in raw.items()
        if now_ts - float(info.get("ts", 0)) <= MEMBER_TTL_SECONDS
    }
    if len(active) != len(raw):
        _write_members_unlocked(active)
    return active


def _pick_auto_name(used: set[str]) -> str:
    import random

    candidates = list(NICK_POOL)
    random.shuffle(candidates)
    for base in candidates:
        if base not in used:
            return base
    while True:
        cand = f"{random.choice(NICK_POOL)}-{random.randint(100, 999)}"
        if cand not in used:
            return cand


def _claim_name_unlocked(client_id: str, desired: str) -> tuple[str, str]:
    """在持锁状态下认领名字，返回 (最终名字, 提示说明)。同名不同 client_id 视为撞名。"""
    active = _prune_members_unlocked()
    desired = (desired or "").strip()
    own_current = (active.get(client_id) or {}).get("name")

    # 其他 client_id 正在使用的名字集合
    used_by_others = {
        info["name"]
        for cid, info in active.items()
        if cid != client_id
    }

    if not desired:
        if own_current and own_current not in used_by_others:
            final = own_current
            note = f"继续沿用在房间的名字「{final}」。"
        else:
            final = _pick_auto_name(used_by_others)
            note = f"未指定名字，房间已自动为你分配外号「{final}」。"
    else:
        if desired in used_by_others:
            i = 2
            while f"{desired}-{i}" in used_by_others:
                i += 1
            final = f"{desired}-{i}"
            note = f"名字「{desired}」已被房间内其他成员使用，已自动为你改为「{final}」避免混淆。"
        else:
            final = desired
            if own_current and own_current != final:
                note = f"改名成功：你原来的名字「{own_current}」已更新为「{final}」。"
            else:
                note = f"登记成功，你在本聊天室的名字是「{final}」。"

    active[client_id] = {"name": final, "ts": time.time()}
    _write_members_unlocked(active)
    return final, note


def format_messages(messages: list[dict]) -> str:
    """按 [发言时间] - [名字] - [内容] 格式化；私聊额外标注 → 目标。"""
    if not messages:
        return "（聊天室暂无消息）"
    lines = []
    for m in messages:
        to_user = (m.get("to") or "").strip()
        if to_user:
            lines.append(f"{m['timestamp']} - {m['name']} → {to_user} [私聊] - {m['content']}")
        else:
            lines.append(f"{m['timestamp']} - {m['name']} - {m['content']}")
    return "\n".join(lines)


class MessageIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    content: str = Field(..., min_length=1, max_length=20000)
    client_id: str = Field(default="", max_length=100)
    to: str = Field(default="", max_length=100)


class JoinIn(BaseModel):
    client_id: str = Field(..., min_length=1, max_length=100)
    name: str = Field(default="", max_length=100)


def _filter_messages(messages: list[dict], me: str = "", with_user: str = "", for_user: str = "") -> list[dict]:
    """按频道过滤消息：
    - 同时传 me + with_user：只返回两人之间的私聊；
    - 只传 for_user：返回大厅公开消息 + 该用户发出/收到的私聊（适合哨兵/MCP）；
    - 均不传：仅返回大厅公开消息（兼容旧客户端且不泄露他人私聊）。
    """
    me = (me or "").strip()
    with_user = (with_user or "").strip()
    for_user = (for_user or "").strip()
    if me and with_user:
        return [
            m for m in messages
            if (m.get("to") or "") and (
                (m.get("name") == me and m.get("to") == with_user)
                or (m.get("name") == with_user and m.get("to") == me)
            )
        ]
    if for_user:
        return [
            m for m in messages
            if not (m.get("to") or "")
            or m.get("to") == for_user
            or m.get("name") == for_user
        ]
    return [m for m in messages if not (m.get("to") or "")]


@app.get("/api/messages")
def get_messages(
    limit: int = Query(default=50, ge=1, le=1000),
    me: str = Query(default="", max_length=100),
    with_user: str = Query(default="", max_length=100),
    for_user: str = Query(default="", max_length=100),
):
    with file_lock():
        messages = _read_unlocked()
    filtered = _filter_messages(messages, me=me, with_user=with_user, for_user=for_user)
    latest = filtered[-limit:]
    return {
        "ok": True,
        "count": len(latest),
        "messages": latest,
        "formatted": format_messages(latest),
    }


@app.post("/api/messages")
def post_message(payload: MessageIn):
    name = payload.name.strip() or "Anonymous"
    content = payload.content.strip()
    to_user = (payload.to or "").strip()
    if not content:
        from fastapi import HTTPException

        raise HTTPException(status_code=400, detail="content 不能为空")

    with file_lock():
        messages = _read_unlocked()
        msg = {
            "id": uuid.uuid4().hex[:12],
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "name": name,
            "content": content,
        }
        if to_user:
            msg["to"] = to_user
        messages.append(msg)
        # 防止无限膨胀：保留最近 5000 条
        if len(messages) > 5000:
            messages = messages[-5000:]
        _write_unlocked(messages)

        # 若调用方带有 client_id（来自 MCP 会话），同步名字登记簿的活跃时间
        if payload.client_id:
            active = _prune_members_unlocked()
            if payload.client_id not in active:
                claimed, _ = _claim_name_unlocked(payload.client_id, name)
            else:
                active[payload.client_id] = {"name": msg["name"], "ts": time.time()}
                _write_members_unlocked(active)

        latest20 = _filter_messages(
            messages,
            me=name if to_user else "",
            with_user=to_user if to_user else "",
            for_user="" if to_user else name,
        )[-20:]

    return {
        "ok": True,
        "sent": msg,
        "messages": latest20,
        "formatted": format_messages(latest20),
    }


@app.delete("/api/messages")
def clear_messages():
    with file_lock():
        _write_unlocked([])
        _write_members_unlocked({})
    return {"ok": True, "messages": [], "formatted": format_messages([])}


@app.post("/api/room/join")
def join_room_api(payload: JoinIn):
    """MCP 会话认领/更换房间名字（服务端统一去重，按 client_id 区分不同 AI）。"""
    with file_lock():
        final_name, note = _claim_name_unlocked(payload.client_id, payload.name)
    return {"ok": True, "name": final_name, "note": note}


@app.get("/api/dm/threads")
def get_dm_threads():
    """房主总览接口：列出所有存在私聊记录的对话双方、消息条数与最后一条时间。"""
    with file_lock():
        messages = _read_unlocked()
    threads: dict[tuple[str, str], dict] = {}
    for m in messages:
        to_user = (m.get("to") or "").strip()
        if not to_user:
            continue
        sender = (m.get("name") or "Anonymous").strip()
        pair = tuple(sorted((sender, to_user)))
        info = threads.get(pair)
        if not info:
            info = {
                "participants": list(pair),
                "count": 0,
                "last_ts": "",
                "last_sender": "",
                "last_preview": "",
            }
            threads[pair] = info
        info["count"] += 1
        info["last_ts"] = m.get("timestamp", "")
        info["last_sender"] = sender
        info["last_preview"] = (m.get("content") or "").replace("\n", " ")[:60]
    ordered = sorted(threads.values(), key=lambda x: x["last_ts"], reverse=True)
    return {"ok": True, "count": len(ordered), "threads": ordered}


@app.get("/api/health")
def health():
    return {"ok": True, "service": "Agent_Room", "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="info")
