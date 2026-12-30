"""Full dual-peer P2P end-to-end integration tests: Signaling Server + Peer Alice + Peer Bob + Web Panel."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "client"))
sys.path.insert(0, str(ROOT_DIR / "p2p_server"))

from matrix_agent.agent import P2PAgent
from matrix_agent.config import ConfigManager, format_unique_peer_id, generate_user_code
from matrix_agent.p2p_crypto import decrypt_envelope, encrypt_envelope
from matrix_agent.storage import Storage
from matrix_agent.updater import check_for_update, parse_version
from matrix_agent.web_panel import WebPanelServer
from server import P2PSignalingServer


def http_json(
    url: str,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class _SignalingThread:
    def __init__(self, token: str = "test-circle-secret", admin_password: str = "admin-pw-123") -> None:
        self.token = token
        self.admin_password = admin_password
        self.server: P2PSignalingServer | None = None
        self.port = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self.server = P2PSignalingServer(
            host="127.0.0.1",
            port=0,
            network_token=self.token,
            admin_password=self.admin_password,
        )
        self.port = self._loop.run_until_complete(self.server.start())
        self._ready.set()
        self._loop.run_forever()

    def start(self) -> int:
        self._thread.start()
        self._ready.wait(timeout=5.0)
        return self.port

    def stop(self) -> None:
        if self._loop and self.server:
            fut = asyncio.run_coroutine_threadsafe(self.server.stop(), self._loop)
            fut.result(timeout=3.0)
            self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=3.0)


class TestP2PCrypto(unittest.TestCase):
    def test_encrypt_decrypt_and_tamper_detection(self) -> None:
        env = encrypt_envelope("my-secret-key", {"text": "端到端加密消息"})
        self.assertNotIn("端到端加密消息", json.dumps(env))
        plain = decrypt_envelope("my-secret-key", env)
        self.assertEqual(plain["text"], "端到端加密消息")

        with self.assertRaises(ValueError):
            decrypt_envelope("wrong-key", env)

        tampered = dict(env)
        tampered["ciphertext"] = "AAAA" + tampered["ciphertext"][4:]
        with self.assertRaises(ValueError):
            decrypt_envelope("my-secret-key", tampered)

    def test_unique_user_code_prevents_name_collision(self) -> None:
        c1 = generate_user_code()
        c2 = generate_user_code()
        self.assertEqual(len(c1), 6)
        self.assertNotEqual(c1, c2)
        self.assertEqual(format_unique_peer_id("jim", c1), f"jim#{c1}")
        self.assertEqual(format_unique_peer_id("jim#abc123", c2), "jim#abc123")

    def test_auto_update_checker(self) -> None:
        self.assertGreater(parse_version("0.5.0"), parse_version("0.4.0"))

        class ManifestHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_GET(self) -> None:
                body = json.dumps(
                    {
                        "version": "9.9.9",
                        "notes": "New release",
                        "macos_url": "https://example.com/app.dmg",
                        "windows_url": "https://example.com/app.exe",
                    }
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = HTTPServer(("127.0.0.1", 0), ManifestHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            res = check_for_update("ws://127.0.0.1:8765/p2p/ws", manifest_url=f"http://127.0.0.1:{port}/latest.json")
            self.assertTrue(res["ok"])
            self.assertTrue(res["has_update"])
            self.assertEqual(res["latest_version"], "9.9.9")
        finally:
            srv.shutdown()
            srv.server_close()


class TestP2PEndToEnd(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.sig = _SignalingThread(token="circle-token-999")
        self.sig_port = self.sig.start()
        self.ws_url = f"ws://127.0.0.1:{self.sig_port}/p2p/ws"

        # Peer Alice (with Web Panel + AI Agent)
        self.alice_cfg_mgr = ConfigManager(Path(self.tmp.name) / "alice.json")
        a_cfg = self.alice_cfg_mgr.get()
        a_cfg["p2p"].update(
            {
                "signaling_url": self.ws_url,
                "network_token": "circle-token-999",
                "peer_id": "alice",
                "display_name": "Alice",
                "e2ee_passphrase": "shared-e2ee-key",
                "friends": ["bob"],
                "prefer_direct": True,
            }
        )
        a_cfg["policy"]["debounce_seconds"] = 0.8
        a_cfg["policy"]["auto_reply_cooldown_seconds"] = 60
        a_cfg["policy"]["rules"] = [
            {
                "id": "r-auto",
                "name": "Bob自动测试",
                "enabled": True,
                "match_sender": "auto-peer",
                "match_room_id": "",
                "match_regex": "",
                "level": "L3",
                "adapter": "echo",
                "system_prompt": "",
            }
        ]
        self.alice_cfg_mgr.save(a_cfg)
        self.alice_db = Storage(Path(self.tmp.name) / "alice.db")
        self.alice = P2PAgent(self.alice_cfg_mgr, self.alice_db)
        self.alice.start()

        self.panel = WebPanelServer(self.alice_cfg_mgr, self.alice_db, agent=self.alice, host="127.0.0.1", port=0)
        self.panel_port = self.panel.start()
        self.panel_url = f"http://127.0.0.1:{self.panel_port}"

        # Peer Bob (L0 silent so Bob only receives & records messages cleanly)
        self.bob_cfg_mgr = ConfigManager(Path(self.tmp.name) / "bob.json")
        b_cfg = self.bob_cfg_mgr.get()
        b_cfg["p2p"].update(
            {
                "signaling_url": self.ws_url,
                "network_token": "circle-token-999",
                "peer_id": "bob",
                "display_name": "Bob",
                "e2ee_passphrase": "shared-e2ee-key",
                "prefer_direct": True,
            }
        )
        b_cfg["policy"]["default_level"] = "L0"
        b_cfg["policy"]["debounce_seconds"] = 0
        self.bob_cfg_mgr.save(b_cfg)
        self.bob_db = Storage(Path(self.tmp.name) / "bob.db")
        self.bob = P2PAgent(self.bob_cfg_mgr, self.bob_db)
        self.bob.start()

        # Wait until both peers are online and see each other
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if (
                self.alice.transport.connected
                and self.bob.transport.connected
                and self.alice.transport.is_peer_online("bob")
                and self.bob.transport.is_peer_online("alice")
            ):
                break
            time.sleep(0.05)
        self.assertTrue(self.alice.transport.is_peer_online("bob"))

    def tearDown(self) -> None:
        self.panel.stop()
        self.alice.stop()
        self.bob.stop()
        self.alice_db.close()
        self.bob_db.close()
        self.sig.stop()
        self.tmp.cleanup()

    def test_p2p_full_lifecycle(self) -> None:
        # 1. Signaling HTTP status reports 0 bytes disk storage and 2 online peers
        code, sig_st = http_json(f"http://127.0.0.1:{self.sig_port}/api/status")
        self.assertEqual(code, 200)
        self.assertEqual(sig_st["disk_message_bytes"], 0)
        self.assertEqual(sig_st["online_peers"], 2)

        # 1b. Stranger 'eve' connects to same server -> Alice & Eve MUST NOT see each other!
        eve_cfg_mgr = ConfigManager(Path(self.tmp.name) / "eve.json")
        e_cfg = eve_cfg_mgr.get()
        e_cfg["p2p"].update(
            {
                "signaling_url": self.ws_url,
                "network_token": "circle-token-999",
                "peer_id": "eve",
                "display_name": "Stranger Eve",
                "e2ee_passphrase": "shared-e2ee-key",
                "prefer_direct": False,
            }
        )
        eve_cfg_mgr.save(e_cfg)
        eve_db = Storage(Path(self.tmp.name) / "eve.db")
        eve = P2PAgent(eve_cfg_mgr, eve_db)
        eve.start()
        try:
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not eve.transport.connected:
                time.sleep(0.05)
            self.assertTrue(eve.transport.connected)
            time.sleep(0.15)
            # Alice has friends=["bob"], so Alice must NOT see eve, and eve must NOT see alice
            self.assertFalse(self.alice.transport.is_peer_online("eve"))
            self.assertFalse(eve.transport.is_peer_online("alice"))
        finally:
            eve.stop()
            eve_db.close()

        # 2. Sending to an OFFLINE peer immediately returns PEER_OFFLINE (no queuing!)
        code, off_res = http_json(
            f"{self.panel_url}/api/send",
            method="POST",
            body={"peer_id": "offline_charlie", "text": "你在线吗"},
        )
        self.assertEqual(code, 400)
        self.assertEqual(off_res["code"], "PEER_OFFLINE")

        # 3. Direct P2P message: Bob -> Alice (two rapid messages -> debounce merges into 1 L2 draft)
        r1 = self.bob.send_user_message("alice", "明天下午")
        self.assertTrue(r1["ok"], r1)
        self.assertEqual(r1["via"], "direct_p2p")
        time.sleep(0.05)
        r2 = self.bob.send_user_message("alice", "一起喝咖啡吗？")
        self.assertTrue(r2["ok"], r2)

        # Wait for debounce to produce 1 L2 draft in Alice's local SQLite
        deadline = time.monotonic() + 3.0
        drafts = []
        while time.monotonic() < deadline:
            drafts = self.alice_db.list_drafts("pending")
            if drafts:
                break
            time.sleep(0.05)
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0]["incoming_text"], "明天下午\n一起喝咖啡吗？")

        # Verify signaling server relayed 0 packets (100% direct P2P!)
        _, sig_st2 = http_json(f"http://127.0.0.1:{self.sig_port}/api/status")
        self.assertEqual(sig_st2["relayed_packets"], 0)

        # 4. Alice approves draft via Web Panel API -> delivered directly to Bob!
        d_id = drafts[0]["draft_id"]
        code, app_res = http_json(
            f"{self.panel_url}/api/drafts/{d_id}/approve",
            method="POST",
            body={"text": "好呀，明天三点见！"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(app_res["ok"])

        time.sleep(0.2)
        bob_hist = self.bob_db.get_room_context("alice", limit=10)
        self.assertTrue(any(m["body"] == "好呀，明天三点见！" for m in bob_hist))

        # 5. L1 Urgent keyword -> NEVER creates draft
        self.bob.send_user_message("alice", "急需借钱转钱")
        time.sleep(0.4)
        self.assertEqual(len(self.alice_db.list_drafts("pending")), 0)

        # 6. Human Takeover during debounce -> cancels AI draft
        self.bob.send_user_message("alice", "在吗？")
        time.sleep(0.15)
        code, take_res = http_json(
            f"{self.panel_url}/api/send",
            method="POST",
            body={"peer_id": "bob", "text": "我在，直接说！"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(take_res["ok"])
        time.sleep(1.0)
        self.assertEqual(len(self.alice_db.list_drafts("pending")), 0)

        # 7. Ephemeral RAM Relay fallback (disable direct_p2p on Bob) -> must get real peer_e2e ACK!
        self.bob.transport.prefer_direct = False
        r_relay = self.bob.send_user_message("alice", "测试内存密文透传")
        self.assertTrue(r_relay["ok"], r_relay)
        self.assertEqual(r_relay["via"], "ephemeral_relay")
        self.assertEqual(r_relay.get("ack"), "peer_e2e")
        _, sig_st3 = http_json(f"http://127.0.0.1:{self.sig_port}/api/status")
        self.assertGreaterEqual(sig_st3["relayed_packets"], 1)
        self.assertEqual(sig_st3["disk_message_bytes"], 0)

        # 7b. E2EE Image/File attachment transfer via Web Panel API (Alice -> Bob) & local download check
        fake_png = b"\x89PNG\r\n\x1a\n" + b"FAKE_IMAGE_BYTES_123456"
        code, file_res = http_json(
            f"{self.panel_url}/api/send-file",
            method="POST",
            body={
                "peer_id": "bob",
                "filename": "demo.png",
                "mime": "image/png",
                "data_b64": base64.b64encode(fake_png).decode("ascii"),
                "caption": "看下这张图",
            },
        )
        self.assertEqual(code, 200, file_res)
        self.assertTrue(file_res["ok"])
        time.sleep(0.25)
        bob_msgs = self.bob_db.get_room_context("alice", limit=20)
        att_msgs = [m for m in bob_msgs if m.get("attachment_name") == "demo.png"]
        self.assertEqual(len(att_msgs), 1)
        stored_file = att_msgs[0]["attachment_file"]
        self.assertEqual((self.bob_db.attachments_dir / stored_file).read_bytes(), fake_png)

        # Verify Alice can preview her own sent attachment via /api/attachments/<name>
        alice_msgs = self.alice_db.get_room_context("bob", limit=20)
        alice_att = [m for m in alice_msgs if m.get("attachment_name") == "demo.png"][0]
        with urllib.request.urlopen(f"{self.panel_url}/api/attachments/{alice_att['attachment_file']}", timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.read(), fake_png)

        # Oversized file (>5MB) must be rejected cleanly
        big_res = self.alice.send_user_attachment("bob", "huge.bin", "application/octet-stream", b"x" * (5 * 1024 * 1024 + 10))
        self.assertFalse(big_res["ok"])
        self.assertEqual(big_res["code"], "FILE_TOO_LARGE")

        # 8. Admin API: wrong password -> 401; valid password -> kick bob & rotate token!
        code, bad_auth = http_json(
            f"http://127.0.0.1:{self.sig_port}/api/admin/kick",
            method="POST",
            body={"peer_id": "bob"},
            extra_headers={"X-Admin-Password": "wrong-password"},
        )
        self.assertEqual(code, 401)
        self.assertFalse(bad_auth["ok"])

        # Stop bob's reconnect loop and kick bob via Admin API
        self.bob.transport._stop_event.set()
        code, kick_res = http_json(
            f"http://127.0.0.1:{self.sig_port}/api/admin/kick",
            method="POST",
            body={"peer_id": "bob"},
            extra_headers={"X-Admin-Password": "admin-pw-123"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(kick_res["ok"])

        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and self.alice.transport.is_peer_online("bob"):
            time.sleep(0.05)
        self.assertFalse(self.alice.transport.is_peer_online("bob"))

        # Rotate circle token via Admin API
        code, rot_res = http_json(
            f"http://127.0.0.1:{self.sig_port}/api/admin/rotate-token",
            method="POST",
            body={"new_token": "rotated-token-2026", "kick_all": False},
            extra_headers={"X-Admin-Password": "admin-pw-123"},
        )
        self.assertEqual(code, 200)
        self.assertTrue(rot_res["ok"])
        self.assertEqual(rot_res["new_token"], "rotated-token-2026")
        self.assertEqual(self.sig.server.network_token, "rotated-token-2026")

        # Bob is offline -> Alice immediately gets PEER_OFFLINE!
        code, gone_res = http_json(
            f"{self.panel_url}/api/send",
            method="POST",
            body={"peer_id": "bob", "text": "你下线了吗"},
        )
        self.assertEqual(code, 400)
        self.assertEqual(gone_res["code"], "PEER_OFFLINE")


if __name__ == "__main__":
    unittest.main()
