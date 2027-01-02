# -*- coding: utf-8 -*-
"""Automated test suite for web_tool_bridge.py (stdlib unittest + FastAPI TestClient)."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
import web_tool_bridge as wtb  # noqa: E402


class WebToolBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wtb_test_")
        self.root = Path(self._tmp.name)
        self.ws = self.root / "workspace"
        self.outside = self.root / "outside"
        self.ws.mkdir()
        self.outside.mkdir()
        (self.ws / "hello.txt").write_text("line1\nhello world\nline3\n", encoding="utf-8")
        (self.outside / "secret.txt").write_text("outside-ok\n", encoding="utf-8")

        self.orig_cfg = wtb.BRIDGE_CFG_FILE
        self.orig_data = wtb.DATA_DIR
        wtb.DATA_DIR = self.root / "data"
        wtb.BRIDGE_CFG_FILE = wtb.DATA_DIR / "web_tool_bridge.json"
        wtb._write_cfg({
            "allowedDirs": [str(self.ws)],
            "roomServer": "http://127.0.0.1:8765",
            "allowRunCommand": True,
            "autoApprove": True,
            "fullDiskMode": False,
            "maxOutputChars": 12000,
            "agentWorkspaces": {
                "ReadOnlyBot": {
                    "dirs": [str(self.ws)],
                    "allowRunCommand": False,
                    "readOnly": True,
                    "autoApprove": True,
                    "fullDiskMode": False,
                },
            },
        })
        self.client = TestClient(wtb.app, client=("127.0.0.1", 50000))

    def tearDown(self) -> None:
        wtb.BRIDGE_CFG_FILE = self.orig_cfg
        wtb.DATA_DIR = self.orig_data
        self._tmp.cleanup()

    def test_01_whitelist_enforced_and_anti_proxy(self) -> None:
        # Proxy header rejected
        rp = self.client.get("/api/bridge/status", headers={"x-forwarded-for": "1.2.3.4"})
        self.assertEqual(rp.status_code, 403)

        # Outside workspace rejected when fullDiskMode=False
        r = self.client.post(
            "/api/bridge/execute",
            json={"tool": "read_file", "args": {"path": str(self.outside / "secret.txt")}},
        )
        self.assertEqual(r.status_code, 403)

        # Inside workspace succeeds
        r2 = self.client.post(
            "/api/bridge/execute",
            json={"tool": "read_file", "args": {"path": "hello.txt"}},
        )
        self.assertEqual(r2.status_code, 200)
        self.assertIn("hello world", r2.json()["output"])

    def test_02_full_disk_mode_and_read_only_agent(self) -> None:
        # ReadOnlyBot blocked from write_file
        r_ro = self.client.post(
            "/api/bridge/execute",
            json={"tool": "write_file", "args": {"path": "a.txt", "content": "x"}, "agent": "ReadOnlyBot"},
        )
        self.assertEqual(r_ro.status_code, 403)

        # Enable fullDiskMode -> outside dir readable
        rc = self.client.post("/api/bridge/config", json={"fullDiskMode": True})
        self.assertEqual(rc.status_code, 200)
        self.assertTrue(rc.json()["fullDiskMode"])

        r_out = self.client.post(
            "/api/bridge/execute",
            json={"tool": "read_file", "args": {"path": str(self.outside / "secret.txt")}},
        )
        self.assertEqual(r_out.status_code, 200)
        self.assertIn("outside-ok", r_out.json()["output"])

    def test_03_write_edit_search_and_utf8_command(self) -> None:
        rw = self.client.post(
            "/api/bridge/execute",
            json={"tool": "write_file", "args": {"path": "sub/demo.py", "content": "val = 1\n"}},
        )
        self.assertEqual(rw.status_code, 200)
        re_ = self.client.post(
            "/api/bridge/execute",
            json={"tool": "edit_file", "args": {"path": "sub/demo.py", "target": "val = 1", "replacement": "val = 42"}},
        )
        self.assertEqual(re_.status_code, 200)
        rs = self.client.post(
            "/api/bridge/execute",
            json={"tool": "search_files", "args": {"path": "", "query": "demo.py"}},
        )
        self.assertEqual(rs.status_code, 200)
        self.assertIn("sub/demo.py", rs.json()["output"])

        rcmd = self.client.post(
            "/api/bridge/execute",
            json={"tool": "run_command", "args": {"command": "Write-Output '中文测试OK'" if sys.platform == "win32" else "echo 中文测试OK"}},
        )
        self.assertEqual(rcmd.status_code, 200)
        self.assertIn("中文测试OK", rcmd.json()["output"])


if __name__ == "__main__":
    unittest.main()
