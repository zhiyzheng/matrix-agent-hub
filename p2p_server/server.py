#!/usr/bin/env python3
"""Zero-storage P2P Signaling & Ephemeral E2EE Relay Server (with Admin Controls).

Design guarantees:
- ZERO chat messages, ZERO media, ZERO user databases written to disk.
- Holds ONLY an in-memory map of currently online peers.
- If the target peer is offline, immediately responds with PEER_OFFLINE (no queuing).
- Supports direct P2P endpoint exchange + ephemeral RAM relay fallback.
- Includes password-protected Admin controls: one-click kick peer & rotate circle token.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import signal
import struct
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

STATUS_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AgentLink P2P 信令节点管理台</title>
  <style>
    body { margin: 0; background: #0c0f14; color: #e6edf3; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; padding: 28px; }
    .wrap { max-width: 820px; margin: 0 auto; }
    .card { background: #151a24; border: 1px solid #232a38; border-radius: 10px; padding: 18px; margin-bottom: 16px; }
    h1 { margin: 0 0 6px; font-size: 21px; }
    .muted { color: #8b949e; font-size: 13px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 16px 0; }
    .val { font-size: 20px; font-weight: 700; font-family: ui-monospace, monospace; margin-top: 6px; }
    .badge { display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 12px; background: rgba(34,197,94,0.14); color: #22c55e; border: 1px solid rgba(34,197,94,0.3); }
    code { font-family: ui-monospace, monospace; background: #0d1118; padding: 2px 6px; border-radius: 4px; border: 1px solid #232a38; }
    .peer { padding: 10px 8px; border-bottom: 1px solid #232a38; font-family: ui-monospace, monospace; font-size: 13px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
    .peer:last-child { border-bottom: none; }
    .row { display: flex; gap: 10px; align-items: center; flex-wrap: wrap; margin-top: 10px; }
    input { background: #0d1118; color: #e6edf3; border: 1px solid #232a38; border-radius: 7px; padding: 8px 10px; font-size: 13px; }
    .btn { background: #1f2736; color: #e6edf3; border: 1px solid #334155; padding: 7px 13px; border-radius: 7px; cursor: pointer; font-size: 13px; }
    .btn:hover { background: #293548; }
    .btn.primary { background: #3b82f6; border-color: #3b82f6; color: #fff; }
    .btn.danger { color: #fca5a5; border-color: rgba(239,68,68,0.45); background: rgba(239,68,68,0.1); }
    .btn.sm { padding: 4px 10px; font-size: 12px; }
    .msg { margin-top: 10px; font-size: 13px; font-family: ui-monospace, monospace; color: #93c5fd; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
        <h1>AgentLink P2P 信令节点管理台</h1>
        <span class="badge">Zero-Storage · 纯内存运行</span>
      </div>
      <p class="muted">云端仅维护在线 Peer 内存路由表，不存任何聊天记录或离线队列；用户离线即不收发。</p>
      <div class="grid" id="stats"></div>
    </div>

    <div class="card">
      <strong>管理员操作（需输入管理员密码）</strong>
      <div class="row">
        <input id="admin-pass" type="password" placeholder="输入管理员密码" style="min-width:220px;" />
        <input id="new-token" placeholder="自定义新圈子口令（留空则自动随机生成）" style="flex:1;min-width:220px;" />
        <button class="btn primary" onclick="rotateToken()">一键更换圈子口令</button>
      </div>
      <div class="row">
        <label style="font-size:12px;color:#8b949e;">
          <input id="kick-all-on-rotate" type="checkbox" style="width:auto;vertical-align:middle;" />
          换口令时同时将当前所有已连接节点踢下线（强制用新口令重连）
        </label>
      </div>
      <div class="msg" id="admin-msg"></div>
    </div>

    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <strong>当前在线节点</strong>
        <button class="btn sm" onclick="load()">刷新</button>
      </div>
      <div id="peers" style="margin-top:10px;" class="muted">加载中...</div>
    </div>
  </div>
<script>
const base = location.pathname.endsWith('/') ? location.pathname : location.pathname + '/';
function esc(s) { return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function getAdminPass() { return document.getElementById('admin-pass').value; }
function setMsg(text, isErr = false) {
  const el = document.getElementById('admin-msg');
  el.style.color = isErr ? '#f87171' : '#4ade80';
  el.textContent = text;
}

async function load() {
  const res = await fetch(base + 'api/status');
  const d = await res.json();
  document.getElementById('stats').innerHTML = [
    ['在线节点数', d.online_peers],
    ['累计透传密文包', d.relayed_packets],
    ['磁盘消息存储', '0 Bytes'],
    ['运行时长', d.uptime_seconds + 's'],
  ].map(([k,v]) => `<div class="card" style="margin:0;"><div class="muted">${k}</div><div class="val">${v}</div></div>`).join('');
  const box = document.getElementById('peers');
  if (!d.peers.length) {
    box.innerHTML = '<div class="muted">当前无在线节点</div>';
  } else {
    box.innerHTML = d.peers.map(p => `
      <div class="peer">
        <span>🟢 ${esc(p.peer_id)} (${esc(p.display_name || p.peer_id)}) · ${p.has_direct ? '直连可用' : '密文透传'}</span>
        <button class="btn sm danger" onclick="kickPeer('${esc(p.peer_id)}')">踢下线</button>
      </div>
    `).join('');
  }
}

async function kickPeer(peerId) {
  const pw = getAdminPass();
  if (!pw) return setMsg('请先在上方输入管理员密码', true);
  const res = await fetch(base + 'api/admin/kick', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Admin-Password': pw },
    body: JSON.stringify({ peer_id: peerId }),
  });
  const d = await res.json();
  setMsg(d.message || d.error || '操作完成', !d.ok);
  load();
}

async function rotateToken() {
  const pw = getAdminPass();
  if (!pw) return setMsg('请先输入管理员密码', true);
  const custom = document.getElementById('new-token').value.trim();
  const kickAll = document.getElementById('kick-all-on-rotate').checked;
  const res = await fetch(base + 'api/admin/rotate-token', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Admin-Password': pw },
    body: JSON.stringify({ new_token: custom, kick_all: kickAll }),
  });
  const d = await res.json();
  if (d.ok) {
    setMsg(`✅ 口令已更新！新圈子准入口令：${d.new_token}（已断开 ${d.kicked_count} 个旧连接）`, false);
    document.getElementById('new-token').value = '';
    load();
  } else {
    setMsg('❌ ' + (d.error || '操作失败'), true);
  }
}

load();
setInterval(load, 4000);
</script>
</body>
</html>
"""


@dataclass
class OnlinePeer:
    peer_id: str
    display_name: str
    direct_url: str
    writer: asyncio.StreamWriter
    friends: set[str] = field(default_factory=set)
    connected_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)


async def ws_send_frame(writer: asyncio.StreamWriter, payload: bytes, opcode: int = 0x1) -> None:
    header = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(127)
        header.extend(struct.pack("!Q", length))
    writer.write(bytes(header) + payload)
    await writer.drain()


async def ws_send_json(writer: asyncio.StreamWriter, obj: dict[str, Any]) -> None:
    raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    await ws_send_frame(writer, raw, opcode=0x1)


async def ws_read_frame(reader: asyncio.StreamReader, max_size: int = 10 * 1024 * 1024) -> tuple[int, bytes] | None:
    try:
        hdr = await reader.readexactly(2)
    except (asyncio.IncompleteReadError, ConnectionResetError, OSError):
        return None
    b1, b2 = hdr[0], hdr[1]
    opcode = b1 & 0x0F
    masked = (b2 & 0x80) != 0
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]
    if length > max_size:
        raise ValueError("WebSocket frame too large")

    mask_key = await reader.readexactly(4) if masked else b""
    data = bytearray(await reader.readexactly(length)) if length > 0 else bytearray()
    if masked and length > 0:
        for i in range(length):
            data[i] ^= mask_key[i % 4]
    return opcode, bytes(data)


class P2PSignalingServer:
    """Stateless, in-memory P2P signaling & ephemeral E2EE relay server with Admin API."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        network_token: str = "",
        admin_password: str = "",
        env_file: str = "",
    ) -> None:
        self.host = host
        self.port = port
        self.network_token = network_token.strip()
        self.admin_password = admin_password.strip()
        self.env_file = env_file.strip()
        self.started_at = time.time()
        self.relayed_packets = 0
        self.peers: dict[str, OnlinePeer] = {}
        self._server: asyncio.AbstractServer | None = None

    def _peer_list_payload(self, for_peer: OnlinePeer | None = None) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for p in self.peers.values():
            if for_peer is not None and p.peer_id != for_peer.peer_id:
                # Strict friends whitelist: if viewer configured friends, only show listed friends
                if for_peer.friends and p.peer_id not in for_peer.friends:
                    continue
                # If the other peer configured a whitelist and didn't include viewer, hide them too
                if p.friends and for_peer.peer_id not in p.friends:
                    continue
            result.append(
                {
                    "peer_id": p.peer_id,
                    "display_name": p.display_name,
                    "direct_url": p.direct_url,
                    "connected_at": p.connected_at,
                }
            )
        return result

    def _persist_env_token(self, new_token: str) -> None:
        if not self.env_file:
            return
        env_path = Path(self.env_file)
        lines: list[str] = []
        replaced = False
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                if line.startswith("P2P_NETWORK_TOKEN="):
                    lines.append(f"P2P_NETWORK_TOKEN={new_token}")
                    replaced = True
                else:
                    lines.append(line)
        if not replaced:
            lines.append(f"P2P_NETWORK_TOKEN={new_token}")
        env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        try:
            os.chmod(env_path, 0o600)
        except OSError:
            pass

    def _check_admin(self, headers: dict[str, str]) -> bool:
        if not self.admin_password:
            return False
        provided = headers.get("x-admin-password", "")
        return hmac.compare_digest(provided, self.admin_password)

    async def kick_peer(self, peer_id: str) -> bool:
        peer = self.peers.pop(peer_id, None)
        if not peer:
            return False
        try:
            await ws_send_json(peer.writer, {"type": "error", "code": "KICKED", "message": "已被管理员踢下线"})
            await ws_send_frame(peer.writer, b"", opcode=0x8)
        except Exception:
            pass
        try:
            peer.writer.close()
        except Exception:
            pass
        await self._broadcast_presence()
        return True

    async def _broadcast_presence(self) -> None:
        dead: list[str] = []
        for pid, peer in list(self.peers.items()):
            try:
                payload = {"type": "presence", "peers": self._peer_list_payload(for_peer=peer)}
                await ws_send_json(peer.writer, payload)
            except Exception:
                dead.append(pid)
        for pid in dead:
            self.peers.pop(pid, None)

    async def _send_http(
        self,
        writer: asyncio.StreamWriter,
        status: str,
        content_type: str,
        body: bytes,
    ) -> None:
        resp = (
            f"HTTP/1.1 {status}\r\n"
            f"Content-Type: {content_type}\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Access-Control-Allow-Origin: *\r\n"
            "Connection: close\r\n\r\n"
        ).encode("utf-8") + body
        writer.write(resp)
        await writer.drain()
        writer.close()

    async def _handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        registered_peer_id: str | None = None
        try:
            raw_req = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=10.0)
        except Exception:
            writer.close()
            return

        lines = raw_req.decode("utf-8", errors="replace").split("\r\n")
        if not lines or " " not in lines[0]:
            writer.close()
            return
        method, target, *_ = lines[0].split(" ")
        headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().lower()] = v.strip()

        parsed = urllib.parse.urlparse(target)
        path = parsed.path

        # HTTP endpoints (Status Dashboard + Admin Controls)
        if headers.get("upgrade", "").lower() != "websocket":
            body_bytes = b""
            content_len = int(headers.get("content-length", "0") or "0")
            if content_len > 0 and content_len < 1024 * 1024:
                try:
                    body_bytes = await asyncio.wait_for(reader.readexactly(content_len), timeout=5.0)
                except Exception:
                    body_bytes = b""

            if method == "GET" and (path.endswith("/api/status") or path == "/api/status"):
                status_data = {
                    "ok": True,
                    "mode": "p2p-zero-storage",
                    "online_peers": len(self.peers),
                    "relayed_packets": self.relayed_packets,
                    "disk_message_bytes": 0,
                    "admin_enabled": bool(self.admin_password),
                    "uptime_seconds": int(time.time() - self.started_at),
                    "peers": [
                        {
                            "peer_id": p.peer_id,
                            "display_name": p.display_name,
                            "has_direct": bool(p.direct_url),
                            "connected_at": int(p.connected_at),
                        }
                        for p in self.peers.values()
                    ],
                }
                await self._send_http(
                    writer,
                    "200 OK",
                    "application/json; charset=utf-8",
                    json.dumps(status_data, ensure_ascii=False).encode("utf-8"),
                )
                return

            if method == "POST" and path.endswith("/api/admin/kick"):
                if not self._check_admin(headers):
                    await self._send_http(
                        writer,
                        "401 Unauthorized",
                        "application/json; charset=utf-8",
                        json.dumps({"ok": False, "error": "管理员密码错误"}, ensure_ascii=False).encode("utf-8"),
                    )
                    return
                try:
                    payload = json.loads(body_bytes.decode("utf-8") or "{}")
                except Exception:
                    payload = {}
                target_pid = str(payload.get("peer_id", "")).strip()
                kicked = await self.kick_peer(target_pid)
                resp_obj = {
                    "ok": kicked,
                    "message": f"已将 {target_pid} 踢下线" if kicked else f"节点 {target_pid} 当前不在线",
                }
                await self._send_http(
                    writer,
                    "200 OK" if kicked else "404 Not Found",
                    "application/json; charset=utf-8",
                    json.dumps(resp_obj, ensure_ascii=False).encode("utf-8"),
                )
                return

            if method == "POST" and path.endswith("/api/admin/rotate-token"):
                if not self._check_admin(headers):
                    await self._send_http(
                        writer,
                        "401 Unauthorized",
                        "application/json; charset=utf-8",
                        json.dumps({"ok": False, "error": "管理员密码错误"}, ensure_ascii=False).encode("utf-8"),
                    )
                    return
                try:
                    payload = json.loads(body_bytes.decode("utf-8") or "{}")
                except Exception:
                    payload = {}
                new_token = str(payload.get("new_token", "")).strip() or secrets.token_hex(12)
                kick_all = bool(payload.get("kick_all", False))
                self.network_token = new_token
                self._persist_env_token(new_token)

                kicked_count = 0
                if kick_all:
                    for pid in list(self.peers.keys()):
                        if await self.kick_peer(pid):
                            kicked_count += 1

                await self._send_http(
                    writer,
                    "200 OK",
                    "application/json; charset=utf-8",
                    json.dumps(
                        {"ok": True, "new_token": new_token, "kicked_count": kicked_count},
                        ensure_ascii=False,
                    ).encode("utf-8"),
                )
                return

            if method == "GET" and path in ("/", "/p2p", "/p2p/"):
                await self._send_http(writer, "200 OK", "text/html; charset=utf-8", STATUS_HTML.encode("utf-8"))
                return

            await self._send_http(writer, "404 Not Found", "application/json", b'{"error":"Not Found"}')
            return

        # RFC 6455 WebSocket handshake
        ws_key = headers.get("sec-websocket-key", "")
        if not ws_key:
            await self._send_http(writer, "400 Bad Request", "text/plain", b"Missing Sec-WebSocket-Key")
            return
        accept = base64.b64encode(hashlib.sha1((ws_key + WS_MAGIC_GUID).encode("ascii")).digest()).decode("ascii")
        handshake = (
            "HTTP/1.1 101 Switching Protocols\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
        ).encode("ascii")
        writer.write(handshake)
        await writer.drain()

        # WebSocket message loop
        try:
            while True:
                frame = await ws_read_frame(reader)
                if frame is None:
                    break
                opcode, data = frame
                if opcode == 0x8:
                    break
                if opcode == 0x9:
                    await ws_send_frame(writer, data, opcode=0xA)
                    continue
                if opcode != 0x1:
                    continue

                try:
                    msg = json.loads(data.decode("utf-8"))
                except Exception:
                    continue

                mtype = str(msg.get("type", ""))
                if mtype == "register":
                    token = str(msg.get("token", "")).strip()
                    if self.network_token and token != self.network_token:
                        await ws_send_json(writer, {"type": "error", "code": "AUTH_FAILED", "message": "圈子口令错误"})
                        break
                    peer_id = str(msg.get("peer_id", "")).strip()
                    if not peer_id:
                        await ws_send_json(writer, {"type": "error", "code": "INVALID_PEER", "message": "缺少 peer_id"})
                        continue
                    registered_peer_id = peer_id
                    raw_friends = msg.get("friends", []) or []
                    friends_set = {str(f).strip() for f in raw_friends if str(f).strip()}
                    peer_obj = OnlinePeer(
                        peer_id=peer_id,
                        display_name=str(msg.get("display_name") or peer_id),
                        direct_url=str(msg.get("direct_url") or ""),
                        writer=writer,
                        friends=friends_set,
                    )
                    self.peers[peer_id] = peer_obj
                    await ws_send_json(
                        writer,
                        {"type": "registered", "peer_id": peer_id, "peers": self._peer_list_payload(for_peer=peer_obj)},
                    )
                    await self._broadcast_presence()
                    continue

                if not registered_peer_id:
                    await ws_send_json(writer, {"type": "error", "code": "NOT_REGISTERED", "message": "请先注册节点"})
                    continue

                if mtype == "ping":
                    peer = self.peers.get(registered_peer_id)
                    if peer:
                        peer.last_seen = time.time()
                    await ws_send_json(writer, {"type": "pong", "ts": time.time()})
                    continue

                if mtype == "peer_ack":
                    # End-to-end delivery receipt from receiver device -> forward directly to original sender
                    target_id = str(msg.get("to", "")).strip()
                    target_peer = self.peers.get(target_id)
                    if target_peer:
                        try:
                            forward = {
                                "type": "peer_ack",
                                "from": registered_peer_id,
                                "msg_id": str(msg.get("msg_id", "")),
                                "via": "ephemeral_relay",
                            }
                            await ws_send_json(target_peer.writer, forward)
                        except Exception:
                            self.peers.pop(target_id, None)
                            await self._broadcast_presence()
                    continue

                if mtype in ("relay_packet", "webrtc_signal"):
                    target_id = str(msg.get("to", "")).strip()
                    msg_id = str(msg.get("msg_id", ""))
                    target_peer = self.peers.get(target_id)
                    if not target_peer:
                        await ws_send_json(
                            writer,
                            {
                                "type": "delivery_error",
                                "code": "PEER_OFFLINE",
                                "to": target_id,
                                "msg_id": msg_id,
                                "message": f"对方 ({target_id}) 当前离线，P2P 模式下不暂存离线消息",
                            },
                        )
                        continue
                    if target_peer.friends and registered_peer_id not in target_peer.friends:
                        await ws_send_json(
                            writer,
                            {
                                "type": "delivery_error",
                                "code": "NOT_FRIENDS",
                                "to": target_id,
                                "msg_id": msg_id,
                                "message": f"对方 ({target_id}) 未将你加入好友白名单，已拒收",
                            },
                        )
                        continue
                    try:
                        forward = dict(msg)
                        forward["from"] = registered_peer_id
                        await ws_send_json(target_peer.writer, forward)
                        self.relayed_packets += 1
                        # NOTE: Do NOT fake delivery_ack from the server!
                        # Sender waits for real end-to-end `peer_ack` from receiver's device after decryption.
                    except Exception:
                        self.peers.pop(target_id, None)
                        await self._broadcast_presence()
                        await ws_send_json(
                            writer,
                            {
                                "type": "delivery_error",
                                "code": "PEER_OFFLINE",
                                "to": target_id,
                                "msg_id": msg_id,
                                "message": f"对方 ({target_id}) 已断开连接",
                            },
                        )
        finally:
            if registered_peer_id and self.peers.get(registered_peer_id) and self.peers[registered_peer_id].writer is writer:
                self.peers.pop(registered_peer_id, None)
                await self._broadcast_presence()
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def start(self) -> int:
        self._server = await asyncio.start_server(self._handle_connection, self.host, self.port)
        sock = self._server.sockets[0]
        self.port = int(sock.getsockname()[1])
        return self.port

    async def stop(self) -> None:
        for peer in list(self.peers.values()):
            try:
                peer.writer.close()
            except Exception:
                pass
        self.peers.clear()
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None


async def _run_cli(host: str, port: int, token: str, admin_password: str, env_file: str) -> None:
    srv = P2PSignalingServer(
        host=host,
        port=port,
        network_token=token,
        admin_password=admin_password,
        env_file=env_file,
    )
    actual_port = await srv.start()
    print(f"[AgentLink P2P Signaling] Zero-storage server listening on {host}:{actual_port}")
    stop_evt = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_evt.set)
        except NotImplementedError:
            pass
    await stop_evt.wait()
    await srv.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Zero-storage P2P Signaling & Ephemeral Relay Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--token", default=os.environ.get("P2P_NETWORK_TOKEN", ""))
    parser.add_argument("--admin-password", default=os.environ.get("P2P_ADMIN_PASSWORD", ""))
    parser.add_argument("--env-file", default=os.environ.get("P2P_ENV_FILE", ""))
    args = parser.parse_args()
    asyncio.run(_run_cli(args.host, args.port, args.token, args.admin_password, args.env_file))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
