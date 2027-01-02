# -*- coding: utf-8 -*-
"""Automated test suite for Agent_Room server.py (stdlib unittest + FastAPI TestClient).

Runs fully isolated in a temporary DATA_DIR without touching production data/.
Compatible with both `python -m unittest` and `pytest`.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
import server  # noqa: E402


class AgentRoomServerTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ar_test_")
        self.tmp_dir = Path(self._tmp.name)
        self.orig = {
            "DATA_DIR": server.DATA_DIR,
            "DATA_FILE": server.DATA_FILE,
            "MESSAGES_JSONL_FILE": server.MESSAGES_JSONL_FILE,
            "MEMBERS_FILE": server.MEMBERS_FILE,
            "GROUPS_FILE": server.GROUPS_FILE,
            "PROFILES_FILE": server.PROFILES_FILE,
            "CONV_NAMES_FILE": server.CONV_NAMES_FILE,
            "SETTINGS_FILE": server.SETTINGS_FILE,
            "PROACTIVE_STATE_FILE": server.PROACTIVE_STATE_FILE,
            "WEB_BRIDGE_CFG_FILE": server.WEB_BRIDGE_CFG_FILE,
            "AUTH_FILE": server.AUTH_FILE,
            "LOCK_FILE": server.LOCK_FILE,
            "MAX_MESSAGES": server.MAX_MESSAGES,
            "COMPACT_THRESHOLD": server.COMPACT_THRESHOLD,
        }
        server.DATA_DIR = self.tmp_dir
        server.DATA_FILE = self.tmp_dir / "messages.json"
        server.MESSAGES_JSONL_FILE = self.tmp_dir / "messages.jsonl"
        server.MEMBERS_FILE = self.tmp_dir / "members.json"
        server.GROUPS_FILE = self.tmp_dir / "groups.json"
        server.PROFILES_FILE = self.tmp_dir / "profiles.json"
        server.CONV_NAMES_FILE = self.tmp_dir / "conv_names.json"
        server.SETTINGS_FILE = self.tmp_dir / "settings.json"
        server.PROACTIVE_STATE_FILE = self.tmp_dir / "proactive_state.json"
        server.WEB_BRIDGE_CFG_FILE = self.tmp_dir / "web_tool_bridge.json"
        server.AUTH_FILE = self.tmp_dir / "remote_auth.json"
        server.LOCK_FILE = self.tmp_dir / "messages.lock"
        # Reset in-memory caches cleanly
        with server._cache_lock:
            server._messages_cache.update({"path": None, "sig": None, "items": None})
            server._auth_cache.update({"path": None, "sig": None, "data": None})
        self.client = TestClient(server.app)

    def tearDown(self) -> None:
        for k, v in self.orig.items():
            setattr(server, k, v)
        with server._cache_lock:
            server._messages_cache.update({"path": None, "sig": None, "items": None})
            server._auth_cache.update({"path": None, "sig": None, "data": None})
        self._tmp.cleanup()

    def test_01_legacy_messages_json_migrates_to_jsonl(self) -> None:
        legacy = [
            {"id": "m1", "timestamp": "2027-01-01 10:00:00", "name": "坠雨", "content": "旧消息 1"},
            {"id": "m2", "timestamp": "2027-01-01 10:01:00", "name": "Kimi", "content": "旧消息 2"},
        ]
        server.DATA_FILE.write_text(json.dumps(legacy, ensure_ascii=False), encoding="utf-8")

        r = self.client.get("/api/messages?limit=50")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertEqual(body["count"], 2)
        self.assertEqual([m["id"] for m in body["messages"]], ["m1", "m2"])
        self.assertTrue(server.MESSAGES_JSONL_FILE.exists())
        self.assertTrue((self.tmp_dir / "messages.json.migrated.bak").exists())

        # Appending a new message uses O(1) JSONL append and preserves migrated history
        r2 = self.client.post("/api/messages", json={"name": "豆包", "content": "新消息 3"})
        self.assertEqual(r2.status_code, 200)
        lines = [ln for ln in server.MESSAGES_JSONL_FILE.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), 3)

    def test_02_jsonl_compaction_at_threshold(self) -> None:
        server.MAX_MESSAGES = 10
        server.COMPACT_THRESHOLD = 12
        for i in range(15):
            r = self.client.post("/api/messages", json={"name": "Tester", "content": f"msg-{i}"})
            self.assertEqual(r.status_code, 200)
        r = self.client.get("/api/messages?limit=100")
        msgs = r.json()["messages"]
        self.assertLessEqual(len(msgs), 12)
        self.assertEqual(msgs[-1]["content"], "msg-14")
        # Trigger exact trim verification
        lines = [ln for ln in server.MESSAGES_JSONL_FILE.read_text(encoding="utf-8").splitlines() if ln.strip()]
        self.assertEqual(len(lines), len(msgs))

    def test_03_public_group_dm_and_surgical_deletes(self) -> None:
        self.client.post("/api/messages", json={"name": "坠雨", "content": "大厅消息"})
        self.client.post("/api/messages", json={"name": "坠雨", "to": "Kimi", "content": "私聊测试"})
        g = self.client.post("/api/groups", json={"name": "测试组", "creator": "坠雨", "members": ["坠雨", "Kimi"]}).json()["group"]
        self.client.post("/api/messages", json={"name": "Kimi", "group_id": g["id"], "content": "群聊回复"})

        # Clear public only -> keeps DM and group messages
        rc = self.client.delete("/api/messages/public")
        self.assertEqual(rc.status_code, 200)
        self.assertEqual(rc.json()["removed"], 1)

        dm = self.client.get("/api/messages?me=坠雨&with_user=Kimi").json()
        self.assertEqual(dm["count"], 1)
        grp_msgs = self.client.get(f"/api/messages?group_id={g['id']}").json()
        self.assertEqual(grp_msgs["count"], 2)  # welcome + reply

        # Delete DM thread -> keeps group messages
        rd = self.client.delete("/api/dm/threads?a=坠雨&b=Kimi")
        self.assertEqual(rd.status_code, 200)
        self.assertEqual(rd.json()["removed"], 1)
        self.assertEqual(self.client.get("/api/messages?me=坠雨&with_user=Kimi").json()["count"], 0)
        self.assertEqual(self.client.get(f"/api/messages?group_id={g['id']}").json()["count"], 2)

    def test_04_join_dedupe_and_contacts_discover_lifecycle(self) -> None:
        j1 = self.client.post("/api/room/join", json={"client_id": "c1", "name": "ChatGPT"}).json()
        j2 = self.client.post("/api/room/join", json={"client_id": "c2", "name": "ChatGPT"}).json()
        self.assertEqual(j1["name"], "ChatGPT")
        self.assertEqual(j2["name"], "ChatGPT-2")

        self.client.post("/api/messages", json={"name": "DeepSeek", "content": "hello"})
        self.client.post("/api/messages", json={"name": "坠雨", "to": "kimi", "content": "case dedupe"})

        d1 = self.client.post("/api/contacts/discover", json={"owner": "坠雨", "recentDays": 3}).json()
        self.assertIn("ChatGPT", d1["addedIds"])
        self.assertIn("DeepSeek", d1["addedIds"])
        self.assertNotIn("kimi", d1["addedIds"])  # Kimi already in defaults

        # Idempotent second run
        d2 = self.client.post("/api/contacts/discover", json={"owner": "坠雨", "recentDays": 3}).json()
        self.assertEqual(d2["addedIds"], [])

        # Hide + verify skipped + restore
        rm = self.client.delete("/api/profiles/DeepSeek")
        self.assertEqual(rm.status_code, 200)
        d3 = self.client.post("/api/contacts/discover", json={"owner": "坠雨", "recentDays": 3}).json()
        self.assertEqual(d3["addedIds"], [])
        self.assertIn("DeepSeek", d3["hiddenSkipped"])
        d4 = self.client.post("/api/contacts/discover", json={"owner": "坠雨", "recentDays": 3, "includeHidden": True}).json()
        self.assertIn("DeepSeek", d4["addedIds"])

    def test_05_token_cache_and_cors_origin_security(self) -> None:
        tok = server._get_room_token()
        self.assertTrue(len(tok) >= 8)

        # Local loopback request succeeds without token
        self.assertEqual(self.client.get("/api/messages").status_code, 200)

        # Proxied request without token -> 401
        r_unauth = self.client.get("/api/messages", headers={"x-forwarded-for": "203.0.113.9"})
        self.assertEqual(r_unauth.status_code, 401)

        # Proxied request with valid token -> 200
        r_auth = self.client.get(
            "/api/messages",
            headers={"x-forwarded-for": "203.0.113.9", "x-room-token": tok},
        )
        self.assertEqual(r_auth.status_code, 200)

        # Untrusted external Origin hitting local port -> 401 AND no ACAO header; OPTIONS -> 403
        r_evil_opt = self.client.options("/api/messages", headers={"Origin": "https://evil.example.com"})
        self.assertEqual(r_evil_opt.status_code, 403)
        r_evil_get = self.client.get("/api/messages", headers={"Origin": "https://evil.example.com"})
        self.assertEqual(r_evil_get.status_code, 401)
        self.assertNotIn("access-control-allow-origin", {k.lower() for k in r_evil_get.headers.keys()})

        # Allowed desktop file:// (Origin: null) and loopback origin receive ACAO
        r_null = self.client.get("/api/messages", headers={"Origin": "null"})
        self.assertEqual(r_null.status_code, 200)
        self.assertEqual(r_null.headers.get("access-control-allow-origin"), "null")

        # Token rotation invalidates cache immediately
        rot = self.client.post("/api/remote/token", json={"token": "new-secret-2027"}).json()
        self.assertEqual(rot["token"], "new-secret-2027")
        self.assertEqual(
            self.client.get("/api/messages", headers={"x-forwarded-for": "203.0.113.9", "x-room-token": tok}).status_code,
            401,
        )
        self.assertEqual(
            self.client.get("/api/messages", headers={"x-forwarded-for": "203.0.113.9", "x-room-token": "new-secret-2027"}).status_code,
            200,
        )

    def test_06_proactive_ticket_and_atomic_consume(self) -> None:
        self.client.put("/api/profiles/Kimi", json={"proactive": True})
        t = self.client.post("/api/proactive/test/Kimi", json={"kind": "topic"})
        self.assertEqual(t.status_code, 200)

        p1 = self.client.get("/api/proactive/tickets/Kimi?consume=true").json()
        self.assertEqual(p1["count"], 1)
        p2 = self.client.get("/api/proactive/tickets/Kimi?consume=true").json()
        self.assertEqual(p2["count"], 0)


if __name__ == "__main__":
    unittest.main()
