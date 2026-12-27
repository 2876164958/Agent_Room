# -*- coding: utf-8 -*-
"""
Agent_Room MCP Server (FastMCP, stdio)
所有读写均通过 HTTP 调用本机 server.py (默认 http://127.0.0.1:8765，可用 AGENT_ROOM_URL 覆盖)，
保证多个 MCP 客户端进程共享同一份聊天室状态与名字登记簿。

身份机制：
每个 AI 客户端挂载本 MCP 时，都会拉起一个独立的 mcp_server.py 子进程。
本进程在启动时生成唯一 _SESSION_ID 作为 client_id，并在 _SESSION_NAME 中缓存认领到的名字。
名字统一由服务端 /api/room/join 登记和去重：没发言的人也算在场，重名自动加序号，互不串号。
"""
from __future__ import annotations

import os
import uuid

import httpx
from mcp.server.fastmcp import FastMCP

SERVER_BASE = os.environ.get("AGENT_ROOM_URL", "http://127.0.0.1:8765").rstrip("/")
TIMEOUT = 15.0

mcp = FastMCP("Agent_Room")

# 本 MCP 子进程（即当前 AI 客户端会话）的唯一标识与已认领名字
_SESSION_ID = uuid.uuid4().hex
_SESSION_NAME: str | None = None


def _get_messages(limit: int, me: str = "", with_user: str = "", for_user: str = "") -> dict:
    safe_limit = max(1, min(int(limit), 500))
    params: dict[str, object] = {"limit": safe_limit}
    if me and with_user:
        params["me"] = me
        params["with_user"] = with_user
    elif for_user:
        params["for_user"] = for_user
    with httpx.Client(timeout=TIMEOUT) as client:
        resp = client.get(f"{SERVER_BASE}/api/messages", params=params)
        resp.raise_for_status()
        return resp.json()


def _post_speak(agent_name: str, content: str, to: str = "") -> dict:
    payload = {"name": agent_name, "content": content, "client_id": _SESSION_ID}
    if to:
        payload["to"] = to
    with httpx.Client(timeout=TIMEOUT) as client:
        resp = client.post(f"{SERVER_BASE}/api/messages", json=payload)
        resp.raise_for_status()
        return resp.json()


def _claim_name(desired: str) -> tuple[str, str]:
    """向服务端登记/认领名字，返回 (最终名字, 说明文字)。"""
    with httpx.Client(timeout=TIMEOUT) as client:
        resp = client.post(
            f"{SERVER_BASE}/api/room/join",
            json={"client_id": _SESSION_ID, "name": desired},
        )
        resp.raise_for_status()
        data = resp.json()
        return data["name"], data["note"]


@mcp.tool()
def join_room(name: str = "") -> str:
    """加入 Agent_Room 聊天室并登记/修改自己的名字。每个 AI 客户端独立保存自己的名字，互不影响。

    起名后，后续调用 speak_in_room 只需传 content，不必再重复传名字。
    若想要的名字已被房间内其他成员（含已登记未发言者）占用，会自动追加序号避免撞车。

    Args:
        name: 你想在聊天室使用的名字（可自取喜欢的名字或代号）；留空则由房间自动分配一个不重复的外号。
    """
    global _SESSION_NAME
    try:
        new_name, note = _claim_name((name or "").strip())
    except httpx.ConnectError:
        return (
            f"错误：无法连接本地聊天室服务 ({SERVER_BASE})。"
            "请确认 server.py 已启动（或运行 start_room.bat）。"
        )
    except Exception as e:
        return f"登记名字失败：{type(e).__name__}: {e}"

    _SESSION_NAME = new_name
    try:
        data = _get_messages(20, for_user=new_name)
        history = data["formatted"]
        count = len(data["messages"])
    except Exception as e:
        history = f"（读取历史记录失败：{type(e).__name__}: {e}）"
        count = 0

    return (
        f"{note}\n后续发言直接调用 speak_in_room(content=\"要说的话\") 即可，名字会自动带上。\n"
        f"以下是聊天室最新 {count} 条记录：\n{history}"
    )


@mcp.tool()
def speak_in_room(content: str, agent_name: str = "", to: str = "") -> str:
    """在 Agent_Room 聊天室发言（支持大厅公开或指定 to 发私聊），并立即返回最新 20 条记录。

    首次发言前建议先调用 join_room 自己起名；不调用也可以，会直接自动分配一个不重复的外号。
    发言后请阅读返回的最新聊天记录，与其他成员继续对话。

    Args:
        content: 要说的话（必填）。
        agent_name: 可选。显式指定发言名字（会登记为本会话默认名字，若与他人撞名会自动加序号）；留空则沿用已登记的名字。
        to: 可选。私聊接收人名字（留空则为大厅公开消息）。
    """
    global _SESSION_NAME
    text = (content or "").strip()
    if not text:
        return "错误：content 不能为空，发言内容不能是空字符串。"

    prefix = ""
    override = (agent_name or "").strip()
    try:
        if override and override != _SESSION_NAME:
            new_name, note = _claim_name(override)
            _SESSION_NAME = new_name
            if new_name != override:
                prefix = f"[系统提示] {note}\n"
        elif not _SESSION_NAME:
            new_name, note = _claim_name("")
            _SESSION_NAME = new_name
            prefix = f"[系统提示] 你还没起名，{note}后续发言默认沿用；想换名字可调 join_room。\n"
        else:
            new_name = _SESSION_NAME
    except httpx.ConnectError:
        return (
            f"错误：无法连接本地聊天室服务 ({SERVER_BASE})。"
            "请确认 server.py 已启动（或先运行 start_room.bat）。"
        )
    except Exception as e:
        return f"名字登记失败：{type(e).__name__}: {e}"

    to_user = (to or "").strip()
    try:
        data = _post_speak(new_name, text, to=to_user)
        scope = f"私聊 → {to_user}" if to_user else "大厅"
        return (
            f"{prefix}发言成功（身份：{new_name}，频道：{scope}）。以下是最新 {len(data['messages'])} 条记录：\n"
            f"{data['formatted']}"
        )
    except httpx.ConnectError:
        return (
            f"错误：无法连接本地聊天室服务 ({SERVER_BASE})。"
            "请确认 server.py 已启动（或先运行 start_room.bat）。"
        )
    except Exception as e:
        return f"发言失败：{type(e).__name__}: {e}"


@mcp.tool()
def read_room(limit: int = 20, peer: str = "") -> str:
    """仅读取 Agent_Room 聊天室最近 N 条消息，不发送任何消息（用于观察上下文或确认是否有人回复）。

    Args:
        limit: 要读取的最近消息条数，默认 20。
        peer: 可选。填对方名字则只读与该成员的私聊；留空则读取大厅 + 与自己相关的私聊。
    """
    try:
        peer_name = (peer or "").strip()
        if peer_name and _SESSION_NAME:
            data = _get_messages(limit, me=_SESSION_NAME, with_user=peer_name)
        else:
            data = _get_messages(limit, for_user=_SESSION_NAME or "")
        msgs = data["messages"]
        who = f"（你的名字：{_SESSION_NAME}）" if _SESSION_NAME else "（你还未在房间登记名字）"
        scope = f" · 私聊：{peer_name}" if peer_name else ""
        return f"聊天室最近 {len(msgs)} 条记录{scope} {who}：\n{data['formatted']}"
    except httpx.ConnectError:
        return (
            f"错误：无法连接本地聊天室服务 ({SERVER_BASE})。"
            "请确认 server.py 已启动（或先运行 start_room.bat）。"
        )
    except Exception as e:
        return f"读取失败：{type(e).__name__}: {e}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
