"""Full end-to-end integration tests: Mock Matrix Server + MatrixAgent + Local Web Config Panel."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))

from matrix_agent.agent import MatrixAgent
from matrix_agent.config import ConfigManager
from matrix_agent.storage import Storage
from matrix_agent.web_panel import WebPanelServer


class MockMatrixServer:
    """In-process Matrix Client-Server v3 mock server for end-to-end testing."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.event_counter = 0
        self.batch_counter = 0
        self.sent_messages: list[dict[str, Any]] = []
        self.joined_rooms: list[str] = []
        self.created_rooms: list[dict[str, Any]] = []
        self._pending_sync_events: list[dict[str, Any]] = []
        self._pending_invites: list[str] = []
        self._sync_cv = threading.Condition(self.lock)

        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), self._make_handler())
        self.port = self._httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        with self._sync_cv:
            self._sync_cv.notify_all()
        self._httpd.shutdown()
        self._httpd.server_close()

    def push_room_event(self, room_id: str, event: dict[str, Any]) -> None:
        with self._sync_cv:
            self.event_counter += 1
            ev = dict(event)
            ev.setdefault("event_id", f"$mock_ev_{self.event_counter}")
            self._pending_sync_events.append({"room_id": room_id, "event": ev})
            self._sync_cv.notify_all()

    def push_invite(self, room_id: str) -> None:
        with self._sync_cv:
            self._pending_invites.append(room_id)
            self._sync_cv.notify_all()

    def wait_for_sent(self, room_id: str, predicate: Any, timeout: float = 5.0) -> dict[str, Any] | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                for msg in self.sent_messages:
                    if msg["room_id"] == room_id and predicate(msg):
                        return msg
            time.sleep(0.05)
        return None

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        srv = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def _json(self, data: Any, status: int = 200) -> None:
                raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _read_json(self) -> dict[str, Any]:
                length = int(self.headers.get("Content-Length", "0") or "0")
                return json.loads(self.rfile.read(length).decode("utf-8")) if length > 0 else {}

            def do_GET(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                if parsed.path == "/_matrix/client/v3/account/whoami":
                    self._json({"user_id": "@alice:chat.local", "device_id": "DEV_AGENT_01"})
                    return

                if parsed.path == "/_matrix/client/v3/sync":
                    qs = urllib.parse.parse_qs(parsed.query)
                    since = qs.get("since", [""])[0]
                    with srv._sync_cv:
                        if not since:
                            srv.batch_counter += 1
                            # Initial sync returns historical noise that Agent MUST skip
                            self._json(
                                {
                                    "next_batch": f"b_{srv.batch_counter}",
                                    "rooms": {
                                        "join": {
                                            "!oldroom:chat.local": {
                                                "timeline": {
                                                    "events": [
                                                        {
                                                            "type": "m.room.message",
                                                            "event_id": "$old_msg_1",
                                                            "sender": "@bob:chat.local",
                                                            "content": {"msgtype": "m.text", "body": "历史旧消息"},
                                                        }
                                                    ]
                                                }
                                            }
                                        }
                                    },
                                }
                            )
                            return

                        if not srv._pending_sync_events and not srv._pending_invites:
                            srv._sync_cv.wait(timeout=0.4)

                        join_map: dict[str, Any] = {}
                        for item in srv._pending_sync_events:
                            r = item["room_id"]
                            join_map.setdefault(r, {"timeline": {"events": []}})
                            join_map[r]["timeline"]["events"].append(item["event"])
                        srv._pending_sync_events.clear()

                        invite_map = {r: {} for r in srv._pending_invites}
                        srv._pending_invites.clear()

                        srv.batch_counter += 1
                        self._json(
                            {
                                "next_batch": f"b_{srv.batch_counter}",
                                "rooms": {"join": join_map, "invite": invite_map},
                            }
                        )
                    return

                self._json({"errcode": "M_UNRECOGNIZED"}, status=404)

            def do_POST(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                body = self._read_json()

                if parsed.path == "/_matrix/client/v3/login":
                    self._json(
                        {
                            "user_id": "@alice:chat.local",
                            "access_token": "tok_mock_secret_123",
                            "device_id": "DEV_AGENT_01",
                        }
                    )
                    return

                if parsed.path == "/_matrix/client/v3/createRoom":
                    with srv.lock:
                        room_id = f"!approval_{len(srv.created_rooms) + 1}:chat.local"
                        srv.created_rooms.append({"room_id": room_id, "body": body})
                    self._json({"room_id": room_id})
                    return

                if parsed.path.startswith("/_matrix/client/v3/rooms/") and parsed.path.endswith("/join"):
                    room_id = urllib.parse.unquote(parsed.path[len("/_matrix/client/v3/rooms/") : -len("/join")])
                    with srv.lock:
                        srv.joined_rooms.append(room_id)
                    self._json({"room_id": room_id})
                    return

                self._json({"errcode": "M_UNRECOGNIZED"}, status=404)

            def do_PUT(self) -> None:
                parsed = urllib.parse.urlparse(self.path)
                body = self._read_json()
                if "/send/m.room.message/" in parsed.path:
                    prefix = "/_matrix/client/v3/rooms/"
                    rest = parsed.path[len(prefix) :]
                    room_part = rest.split("/send/", 1)[0]
                    room_id = urllib.parse.unquote(room_part)
                    with srv.lock:
                        srv.event_counter += 1
                        ev_id = f"$sent_{srv.event_counter}"
                        srv.sent_messages.append({"room_id": room_id, "event_id": ev_id, "body": body.get("body", "")})
                    self._json({"event_id": ev_id})
                    return
                self._json({"errcode": "M_UNRECOGNIZED"}, status=404)

        return Handler


def http_json(url: str, method: str = "GET", body: dict[str, Any] | None = None) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


class TestEndToEndFlow(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.mock_matrix = MockMatrixServer()
        self.cfg_path = Path(self.tmp.name) / "config.json"
        self.db_path = Path(self.tmp.name) / "agent.db"

        self.cfg_mgr = ConfigManager(self.cfg_path)
        cfg = self.cfg_mgr.get()
        cfg["matrix"]["homeserver"] = self.mock_matrix.base_url
        cfg["matrix"]["sync_timeout_ms"] = 500
        cfg["policy"]["debounce_seconds"] = 0.25  # Fast debounce for tests
        cfg["policy"]["auto_reply_cooldown_seconds"] = 60
        cfg["policy"]["rules"] = [
            {
                "id": "r-l3",
                "name": "自动回复测试号",
                "enabled": True,
                "match_sender": "@auto-friend:chat.local",
                "match_room_id": "",
                "match_regex": "",
                "level": "L3",
                "adapter": "echo",
                "system_prompt": "",
            }
        ]
        self.cfg_mgr.save(cfg)

        self.storage = Storage(self.db_path)
        self.agent = MatrixAgent(self.cfg_mgr, self.storage)
        self.agent.start()

        self.panel = WebPanelServer(self.cfg_mgr, self.storage, agent=self.agent, host="127.0.0.1", port=0)
        self.panel_port = self.panel.start()
        self.panel_url = f"http://127.0.0.1:{self.panel_port}"

    def tearDown(self) -> None:
        self.panel.stop()
        self.agent.stop()
        self.storage.close()
        self.mock_matrix.stop()
        self.tmp.cleanup()

    def test_full_lifecycle(self) -> None:
        # 1. Web Panel HTML & Scan API & Route Simulator
        with urllib.request.urlopen(f"{self.panel_url}/", timeout=5) as resp:
            html = resp.read().decode("utf-8")
            self.assertIn("Matrix Agent Hub", html)

        scan_res = http_json(f"{self.panel_url}/api/scan")
        self.assertTrue(any(it["name"] == "echo" and it["installed"] for it in scan_res["items"]))

        test_cli_res = http_json(
            f"{self.panel_url}/api/test-cli",
            method="POST",
            body={
                "command": self.cfg_mgr.get()["cli"]["adapters"]["echo"]["command"],
                "input_mode": "stdin",
                "prompt": "探针测试",
            },
        )
        self.assertTrue(test_cli_res["ok"])
        self.assertIn("探针测试", test_cli_res["output"])

        sim_res = http_json(
            f"{self.panel_url}/api/route-test",
            method="POST",
            body={"sender": "@bob:chat.local", "room_id": "!dm:chat.local", "text": "给我转账验证码"},
        )
        self.assertEqual(sim_res["level"], "L1")

        # 2. Login via Web Panel API -> triggers Agent auto-connect & approval room creation
        login_res = http_json(
            f"{self.panel_url}/api/matrix-login",
            method="POST",
            body={"homeserver": self.mock_matrix.base_url, "username": "alice", "password": "pw"},
        )
        self.assertTrue(login_res["ok"])
        self.assertEqual(login_res["device_id"], "DEV_AGENT_01")

        # Wait for Agent to connect & create approval room
        deadline = time.monotonic() + 5.0
        approval_room = ""
        while time.monotonic() < deadline:
            st = http_json(f"{self.panel_url}/api/status")
            if st.get("connected") and st.get("approval_room_id"):
                approval_room = st["approval_room_id"]
                break
            time.sleep(0.05)
        self.assertTrue(approval_room.startswith("!approval_"))

        # Verify historical backlog from initial sync was NOT replied to
        time.sleep(0.3)
        self.assertEqual(len([m for m in self.mock_matrix.sent_messages if m["room_id"] == "!oldroom:chat.local"]), 0)

        # 3. Auto-join invite
        self.mock_matrix.push_invite("!newinvite:chat.local")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and "!newinvite:chat.local" not in self.mock_matrix.joined_rooms:
            time.sleep(0.05)
        self.assertIn("!newinvite:chat.local", self.mock_matrix.joined_rooms)

        # 4. L1 Urgent keyword -> NEVER calls CLI, NEVER sends message
        self.mock_matrix.push_room_event(
            "!dm_bob:chat.local",
            {"type": "m.room.message", "sender": "@bob:chat.local", "content": {"msgtype": "m.text", "body": "急用借钱五千"}},
        )
        time.sleep(0.4)
        self.assertEqual(len(self.storage.list_drafts("pending")), 0)

        # 5. L2 Debounce Aggregation (2 rapid messages merged into 1 draft) + 👍 Reaction Approval
        self.mock_matrix.push_room_event(
            "!dm_bob:chat.local",
            {"type": "m.room.message", "sender": "@bob:chat.local", "content": {"msgtype": "m.text", "body": "明天下午"}},
        )
        time.sleep(0.05)
        self.mock_matrix.push_room_event(
            "!dm_bob:chat.local",
            {"type": "m.room.message", "sender": "@bob:chat.local", "content": {"msgtype": "m.text", "body": "一起喝咖啡吗？"}},
        )
        approval_card = self.mock_matrix.wait_for_sent(
            approval_room, lambda m: "待审批 #" in m["body"] and "一起喝咖啡吗" in m["body"], timeout=5.0
        )
        self.assertIsNotNone(approval_card)
        drafts = self.storage.list_drafts("pending")
        self.assertEqual(len(drafts), 1)
        self.assertIn("明天下午\n一起喝咖啡吗？", drafts[0]["incoming_text"])

        # Approve via 👍 reaction in approval room
        self.mock_matrix.push_room_event(
            approval_room,
            {
                "type": "m.reaction",
                "sender": "@alice:chat.local",
                "content": {
                    "m.relates_to": {
                        "rel_type": "m.annotation",
                        "event_id": approval_card["event_id"],
                        "key": "👍",
                    }
                },
            },
        )
        sent_to_bob = self.mock_matrix.wait_for_sent("!dm_bob:chat.local", lambda m: "本地模拟回复" in m["body"], timeout=5.0)
        self.assertIsNotNone(sent_to_bob)
        self.assertEqual(len(self.storage.list_drafts("pending")), 0)

        # 6. Human Takeover during debounce window -> cancels AI draft!
        self.mock_matrix.push_room_event(
            "!dm_takeover:chat.local",
            {"type": "m.room.message", "sender": "@carol:chat.local", "content": {"msgtype": "m.text", "body": "在吗？"}},
        )
        time.sleep(0.08)
        # User manually replies on phone before debounce fires
        self.mock_matrix.push_room_event(
            "!dm_takeover:chat.local",
            {"type": "m.room.message", "sender": "@alice:chat.local", "content": {"msgtype": "m.text", "body": "我在呢！"}},
        )
        time.sleep(0.4)
        self.assertEqual(len(self.storage.list_drafts("pending")), 0)

        # 7. L3 Auto-reply -> immediate send, then 2nd message in cooldown downgrades to L2!
        self.mock_matrix.push_room_event(
            "!dm_auto:chat.local",
            {"type": "m.room.message", "sender": "@auto-friend:chat.local", "content": {"msgtype": "m.text", "body": "第一句"}},
        )
        auto_sent = self.mock_matrix.wait_for_sent("!dm_auto:chat.local", lambda m: "第一句" in m["body"], timeout=5.0)
        self.assertIsNotNone(auto_sent)

        # Second message within 60s cooldown -> downgraded to L2 pending draft
        self.mock_matrix.push_room_event(
            "!dm_auto:chat.local",
            {"type": "m.room.message", "sender": "@auto-friend:chat.local", "content": {"msgtype": "m.text", "body": "第二句刷屏"}},
        )
        downgraded_card = self.mock_matrix.wait_for_sent(
            approval_room, lambda m: "待审批 #" in m["body"] and "冷却期" in m["body"], timeout=5.0
        )
        self.assertIsNotNone(downgraded_card)

        # Test Web Panel Draft Approve with custom edited text
        pending_list = http_json(f"{self.panel_url}/api/drafts")["drafts"]
        self.assertEqual(len(pending_list), 1)
        d_id = pending_list[0]["draft_id"]
        approve_res = http_json(
            f"{self.panel_url}/api/drafts/{d_id}/approve",
            method="POST",
            body={"text": "我在面板里改完发给你"},
        )
        self.assertTrue(approve_res["ok"])
        edited_sent = self.mock_matrix.wait_for_sent("!dm_auto:chat.local", lambda m: m["body"] == "我在面板里改完发给你", timeout=3.0)
        self.assertIsNotNone(edited_sent)

        # 8. Verify live logs API has entries
        logs_res = http_json(f"{self.panel_url}/api/logs")
        self.assertTrue(len(logs_res["logs"]) > 0)


if __name__ == "__main__":
    unittest.main()
