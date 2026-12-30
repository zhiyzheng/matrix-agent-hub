"""Full dual-peer P2P end-to-end integration tests: Signaling Server + Peer Alice + Peer Bob + Web Panel."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "client"))
sys.path.insert(0, str(ROOT_DIR / "p2p_server"))

from matrix_agent.agent import P2PAgent
from matrix_agent.config import ConfigManager
from matrix_agent.p2p_crypto import decrypt_envelope, encrypt_envelope
from matrix_agent.storage import Storage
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
