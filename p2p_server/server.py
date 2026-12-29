#!/usr/bin/env python3
"""Zero-storage P2P Signaling & Ephemeral E2EE Relay Server.

Design guarantees:
- ZERO chat messages, ZERO media, ZERO user databases written to disk.
- Holds ONLY an in-memory map of currently online peers.
- If the target peer is offline, immediately responds with PEER_OFFLINE (no queuing).
- Supports direct P2P endpoint exchange (LAN/Tailscale/direct TCP) + ephemeral RAM relay fallback.
- Includes a lightweight built-in status & admin dashboard (no chat content ever exposed).
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import signal
import struct
import time
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

STATUS_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>AgentLink P2P Signaling Node</title>
  <style>
    body { margin: 0; background: #0c0f14; color: #e6edf3; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; padding: 32px; }
    .wrap { max-width: 780px; margin: 0 auto; }
    .card { background: #151a24; border: 1px solid #232a38; border-radius: 10px; padding: 18px; margin-bottom: 16px; }
    h1 { margin: 0 0 6px; font-size: 22px; }
    .muted { color: #8b949e; font-size: 13px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 16px 0; }
    .val { font-size: 20px; font-weight: 700; font-family: ui-monospace, monospace; margin-top: 6px; }
    .badge { display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 12px; background: rgba(34,197,94,0.14); color: #22c55e; border: 1px solid rgba(34,197,94,0.3); }
    code { font-family: ui-monospace, monospace; background: #0d1118; padding: 2px 6px; border-radius: 4px; border: 1px solid #232a38; }
    .peer { padding: 8px 10px; border-bottom: 1px solid #232a38; font-family: ui-monospace, monospace; font-size: 13px; display: flex; justify-content: space-between; }
    .peer:last-child { border-bottom: none; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="card">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <h1>AgentLink P2P 信令节点</h1>
        <span class="badge">Zero-Storage · 纯内存运行</span>
      </div>
      <p class="muted">本节点仅维护在线 Peer 内存路由表，不存储任何聊天记录、不落盘任何离线消息；用户离线即不收发。</p>
      <div class="grid" id="stats"></div>
    </div>
    <div class="card">
      <strong>当前在线节点（仅显示 ID 与上线时间）</strong>
      <div id="peers" style="margin-top:10px;" class="muted">加载中...</div>
    </div>
  </div>
<script>
async function load() {
  const base = location.pathname.endsWith('/') ? location.pathname : location.pathname + '/';
  const res = await fetch(base + 'api/status');
  const d = await res.json();
  document.getElementById('stats').innerHTML = [
    ['在线节点数', d.online_peers],
    ['累计转发密文包', d.relayed_packets],
    ['磁盘消息存储', '0 Bytes'],
    ['运行时长', d.uptime_seconds + 's'],
  ].map(([k,v]) => `<div class="card" style="margin:0;"><div class="muted">${k}</div><div class="val">${v}</div></div>`).join('');
  const box = document.getElementById('peers');
  if (!d.peers.length) {
    box.innerHTML = '<div class="muted">当前无在线节点</div>';
  } else {
    box.innerHTML = d.peers.map(p => `<div class="peer"><span>🟢 ${p.peer_id} (${p.display_name || p.peer_id})</span><span>direct: ${p.has_direct ? 'yes' : 'nat-relay'}</span></div>`).join('');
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
    connected_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)


async def ws_send_frame(writer: asyncio.StreamWriter, payload: bytes, opcode: int = 0x1) -> None:
    """Send an unmasked RFC 6455 server->client WebSocket frame."""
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


async def ws_read_frame(reader: asyncio.StreamReader, max_size: int = 2 * 1024 * 1024) -> tuple[int, bytes] | None:
    """Read one RFC 6455 WebSocket frame from client."""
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
    """Stateless, in-memory P2P signaling & ephemeral E2EE relay server."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765, network_token: str = "") -> None:
        self.host = host
        self.port = port
        self.network_token = network_token.strip()
        self.started_at = time.time()
        self.relayed_packets = 0
        self.peers: dict[str, OnlinePeer] = {}
        self._server: asyncio.AbstractServer | None = None

    def _peer_list_payload(self) -> list[dict[str, Any]]:
        return [
            {
                "peer_id": p.peer_id,
                "display_name": p.display_name,
                "direct_url": p.direct_url,
                "connected_at": p.connected_at,
            }
            for p in self.peers.values()
        ]

    async def _broadcast_presence(self) -> None:
        payload = {"type": "presence", "peers": self._peer_list_payload()}
        dead: list[str] = []
        for pid, peer in list(self.peers.items()):
            try:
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

        # HTTP status & dashboard endpoints
        if headers.get("upgrade", "").lower() != "websocket":
            if path.endswith("/api/status") or path == "/api/status":
                status_data = {
                    "ok": True,
                    "mode": "p2p-zero-storage",
                    "online_peers": len(self.peers),
                    "relayed_packets": self.relayed_packets,
                    "disk_message_bytes": 0,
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
            if path in ("/", "/p2p", "/p2p/"):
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
                if opcode == 0x8:  # Close
                    break
                if opcode == 0x9:  # Ping
                    await ws_send_frame(writer, data, opcode=0xA)
                    continue
                if opcode != 0x1:  # Text frame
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
                    self.peers[peer_id] = OnlinePeer(
                        peer_id=peer_id,
                        display_name=str(msg.get("display_name") or peer_id),
                        direct_url=str(msg.get("direct_url") or ""),
                        writer=writer,
                    )
                    await ws_send_json(
                        writer,
                        {"type": "registered", "peer_id": peer_id, "peers": self._peer_list_payload()},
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

                if mtype in ("relay_packet", "webrtc_signal"):
                    # Strictly ephemeral RAM forwarding — NEVER persisted to disk!
                    target_id = str(msg.get("to", "")).strip()
                    msg_id = str(msg.get("msg_id", ""))
                    target_peer = self.peers.get(target_id)
                    if not target_peer:
                        # Offline = drop immediately, notify sender PEER_OFFLINE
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
                    try:
                        forward = dict(msg)
                        forward["from"] = registered_peer_id
                        await ws_send_json(target_peer.writer, forward)
                        self.relayed_packets += 1
                        await ws_send_json(
                            writer,
                            {"type": "delivery_ack", "to": target_id, "msg_id": msg_id, "via": "ephemeral_relay"},
                        )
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


async def _run_cli(host: str, port: int, token: str) -> None:
    srv = P2PSignalingServer(host=host, port=port, network_token=token)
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
    args = parser.parse_args()
    asyncio.run(_run_cli(args.host, args.port, args.token))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
