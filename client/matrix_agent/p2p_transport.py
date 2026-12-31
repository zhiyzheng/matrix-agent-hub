"""Zero-dependency P2P Transport: Direct LAN/TCP listener + RFC 6455 WSS Signaling & Ephemeral Relay."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import ssl
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

from .p2p_crypto import decrypt_envelope, encrypt_envelope

WS_MAGIC_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024  # 5 MB limit for E2EE image/file transfer

SYSTEM_CA_CANDIDATES = (
    "/etc/ssl/cert.pem",  # macOS system root CA bundle (fixes python.org installer SSL error)
    "/opt/homebrew/etc/openssl@3/cert.pem",
    "/usr/local/etc/openssl@3/cert.pem",
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
)


def build_ssl_context() -> ssl.SSLContext:
    """Create a verified TLS context that also loads macOS/Linux system CAs or certifi."""
    ctx = ssl.create_default_context()
    try:
        import certifi  # type: ignore[import-not-found]
        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    for ca_path in SYSTEM_CA_CANDIDATES:
        if os.path.isfile(ca_path):
            try:
                ctx.load_verify_locations(cafile=ca_path)
            except Exception:
                pass
    return ctx


def _is_usable_lan_ip(ip: str) -> bool:
    if not ip or ip.startswith("127.") or ip.startswith("169.254."):
        return False
    # Skip RFC 2544 VPN/TUN fake-IP ranges (198.18.0.0/15) used by Clash/Surge
    if ip.startswith("198.18.") or ip.startswith("198.19."):
        return False
    return True


def _detect_lan_ip() -> str:
    # 1. On macOS, check en0/en1 physical Wi-Fi/Ethernet first to avoid VPN TUN fake-IPs
    if os.uname().sysname == "Darwin" if hasattr(os, "uname") else False:
        import subprocess
        for iface in ("en0", "en1"):
            try:
                out = subprocess.check_output(["ipconfig", "getifaddr", iface], text=True, timeout=1.0).strip()
                if _is_usable_lan_ip(out):
                    return out
            except Exception:
                pass
    # 2. Cross-platform UDP route probe
    for target in ("223.5.5.5", "8.8.8.8"):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(0.5)
            s.connect((target, 80))
            ip = s.getsockname()[0]
            s.close()
            if _is_usable_lan_ip(ip):
                return ip
        except Exception:
            pass
    return "127.0.0.1"


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("WebSocket connection closed")
        buf.extend(chunk)
    return bytes(buf)


def _ws_client_send(sock: socket.socket, payload: bytes, opcode: int = 0x1) -> None:
    """Send a masked RFC 6455 client->server frame."""
    header = bytearray([0x80 | (opcode & 0x0F)])
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    mask = os.urandom(4)
    header.extend(mask)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    sock.sendall(bytes(header) + masked)


def _ws_client_recv(sock: socket.socket) -> tuple[int, bytes]:
    hdr = _recv_exact(sock, 2)
    b1, b2 = hdr[0], hdr[1]
    opcode = b1 & 0x0F
    masked = (b2 & 0x80) != 0
    length = b2 & 0x7F
    if length == 126:
        length = struct.unpack("!H", _recv_exact(sock, 2))[0]
    elif length == 127:
        length = struct.unpack("!Q", _recv_exact(sock, 8))[0]
    mask = _recv_exact(sock, 4) if masked else b""
    data = _recv_exact(sock, length) if length > 0 else b""
    if masked and data:
        data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
    return opcode, data


class P2PTransport:
    """Manages local direct P2P listener + signaling WebSocket + E2EE send/receive."""

    def __init__(
        self,
        *,
        on_message: Callable[[str, str, str, str], None],
        on_attachment: Callable[[str, dict[str, Any], str, str], None] | None = None,
        on_presence: Callable[[list[dict[str, Any]]], None] | None = None,
        on_log: Callable[[str, str], None] | None = None,
    ) -> None:
        self._on_message = on_message
        self._on_attachment = on_attachment
        self._on_presence = on_presence
        self._on_log = on_log or (lambda _lvl, _msg: None)

        self._stop_event = threading.Event()
        self._ws_lock = threading.RLock()
        self._sock: socket.socket | None = None
        self._ws_thread: threading.Thread | None = None
        self._direct_httpd: ThreadingHTTPServer | None = None
        self._direct_thread: threading.Thread | None = None

        self._peers_lock = threading.RLock()
        self._online_peers: dict[str, dict[str, Any]] = {}

        # Delivery confirmation waiters keyed by msg_id
        self._ack_lock = threading.RLock()
        self._ack_waiters: dict[str, tuple[threading.Event, dict[str, Any]]] = {}

        self.connected = False
        self.last_error = ""
        self.direct_url = ""
        self._direct_port = 0
        self.peer_id = ""
        self.display_name = ""
        self.signaling_url = ""
        self.network_token = ""
        self.e2ee_passphrase = ""
        self.friends: list[str] = []
        self.prefer_direct = True

    def configure(self, p2p_cfg: dict[str, Any]) -> None:
        self.signaling_url = str(p2p_cfg.get("signaling_url", "")).strip()
        self.network_token = str(p2p_cfg.get("network_token", "")).strip()
        self.peer_id = str(p2p_cfg.get("peer_id", "")).strip()
        self.display_name = str(p2p_cfg.get("display_name") or self.peer_id).strip()
        self.e2ee_passphrase = str(p2p_cfg.get("e2ee_passphrase") or self.network_token or "default-p2p-key")
        raw_friends = p2p_cfg.get("friends", []) or []
        self.friends = [str(f).strip() for f in raw_friends if str(f).strip()]
        self.prefer_direct = bool(p2p_cfg.get("prefer_direct", True))

    def get_online_peers(self) -> list[dict[str, Any]]:
        with self._peers_lock:
            return [dict(p) for p in self._online_peers.values()]

    def is_peer_online(self, target_peer_id: str) -> bool:
        with self._peers_lock:
            return target_peer_id in self._online_peers

    # ---- Direct Local P2P Listener ----
    def _start_direct_listener(self, port: int = 0) -> None:
        transport = self

        class DirectHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:  # noqa: N802
                if self.path != "/p2p/direct":
                    self.send_response(404)
                    self.end_headers()
                    return
                try:
                    length = int(self.headers.get("Content-Length", "0") or "0")
                    body = json.loads(self.rfile.read(length).decode("utf-8"))
                    sender = str(body.get("from", "")).strip()
                    msg_id = str(body.get("msg_id") or uuid.uuid4().hex)
                    envelope = body.get("envelope", {})
                    if transport.friends and sender not in transport.friends:
                        raise PermissionError(f"发件人 {sender} 不在好友白名单中")
                    plain = decrypt_envelope(transport.e2ee_passphrase, envelope)
                    transport._dispatch_decrypted(sender, plain, msg_id, "direct_p2p")
                    resp = json.dumps({"ok": True, "via": "direct_p2p"}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)
                except Exception as exc:
                    resp = json.dumps({"ok": False, "error": str(exc)}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)

        try:
            self._direct_httpd = ThreadingHTTPServer(("0.0.0.0", port), DirectHandler)
            actual_port = int(self._direct_httpd.server_address[1])
            self._direct_port = actual_port
            lan_ip = _detect_lan_ip()
            self.direct_url = f"http://{lan_ip}:{actual_port}/p2p/direct"
            self._direct_thread = threading.Thread(
                target=self._direct_httpd.serve_forever, name="p2p-direct-listener", daemon=True
            )
            self._direct_thread.start()
            self._on_log("INFO", f"本地 P2P 直连监听已启动：{self.direct_url}")
        except Exception as exc:
            self.direct_url = ""
            self._on_log("WARN", f"本地直连监听启动失败（将仅使用内存加密透传）：{exc}")

    def start(self, p2p_cfg: dict[str, Any]) -> None:
        self.configure(p2p_cfg)
        self._stop_event.clear()
        direct_port = int(p2p_cfg.get("direct_port", 0) or 0)
        if self.prefer_direct and not self._direct_httpd:
            self._start_direct_listener(port=direct_port)
        if not self._ws_thread or not self._ws_thread.is_alive():
            self._ws_thread = threading.Thread(target=self._ws_loop, name="p2p-signaling-ws", daemon=True)
            self._ws_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.connected = False
        with self._ws_lock:
            if self._sock:
                try:
                    self._sock.close()
                except Exception:
                    pass
                self._sock = None
        if self._direct_httpd:
            self._direct_httpd.shutdown()
            self._direct_httpd.server_close()
            self._direct_httpd = None
        if self._ws_thread and self._ws_thread.is_alive():
            self._ws_thread.join(timeout=2.5)

    def reconnect(self, p2p_cfg: dict[str, Any]) -> None:
        self.configure(p2p_cfg)
        with self._ws_lock:
            if self._sock:
                try:
                    self._sock.close()
                except Exception:
                    pass
                self._sock = None

    def _ws_connect(self, url: str) -> socket.socket:
        parsed = urllib.parse.urlparse(url)
        use_tls = parsed.scheme == "wss"
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if use_tls else 80)
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        raw_sock = socket.create_connection((host, port), timeout=10.0)
        if use_tls:
            ctx = build_ssl_context()
            sock: socket.socket = ctx.wrap_socket(raw_sock, server_hostname=host)
        else:
            sock = raw_sock

        ws_key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {ws_key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
        sock.sendall(req)

        # Read HTTP 101 response headers
        resp = b""
        while b"\r\n\r\n" not in resp:
            chunk = sock.recv(1024)
            if not chunk:
                sock.close()
                raise ConnectionError("信令服务器握手中断")
            resp += chunk
        header_line = resp.split(b"\r\n", 1)[0].decode("ascii", errors="replace")
        if "101" not in header_line:
            sock.close()
            raise ConnectionError(f"WebSocket 握手失败：{header_line}")

        sock.settimeout(30.0)
        return sock

    def _send_ws_json(self, obj: dict[str, Any]) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        with self._ws_lock:
            if not self._sock:
                raise ConnectionError("未连接到 P2P 信令服务器")
            _ws_client_send(self._sock, raw, opcode=0x1)

    def _ws_loop(self) -> None:
        backoff = 1.0
        while not self._stop_event.is_set():
            if not self.signaling_url or not self.peer_id:
                self.connected = False
                self.last_error = "请先在配置台设置 P2P 节点 ID 与信令地址"
                self._stop_event.wait(1.5)
                continue

            sock: socket.socket | None = None
            try:
                sock = self._ws_connect(self.signaling_url)
                with self._ws_lock:
                    self._sock = sock

                # Refresh LAN IP on every (re)connect so switching Wi-Fi restores direct P2P automatically
                if self.prefer_direct and self._direct_port:
                    self.direct_url = f"http://{_detect_lan_ip()}:{self._direct_port}/p2p/direct"

                # Register online presence (with friends whitelist)
                self._send_ws_json(
                    {
                        "type": "register",
                        "peer_id": self.peer_id,
                        "display_name": self.display_name,
                        "token": self.network_token,
                        "direct_url": self.direct_url if self.prefer_direct else "",
                        "friends": self.friends,
                    }
                )
                backoff = 1.0
                last_ping = time.monotonic()

                while not self._stop_event.is_set():
                    if time.monotonic() - last_ping > 8.0:
                        self._send_ws_json({"type": "ping"})
                        last_ping = time.monotonic()
                    try:
                        opcode, data = _ws_client_recv(sock)
                    except socket.timeout:
                        continue
                    if opcode == 0x8:
                        break
                    if opcode == 0x9:
                        with self._ws_lock:
                            _ws_client_send(sock, data, opcode=0xA)
                        continue
                    if opcode != 0x1:
                        continue

                    msg = json.loads(data.decode("utf-8"))
                    self._handle_ws_message(msg)

            except Exception as exc:
                self.connected = False
                self.last_error = str(exc)
                self._on_log("WARN", f"P2P 信令连接断开：{exc}")
                with self._peers_lock:
                    self._online_peers.clear()
                self._stop_event.wait(min(backoff, 15.0))
                backoff = min(backoff * 2.0, 15.0)
            finally:
                self.connected = False
                with self._ws_lock:
                    if self._sock is sock:
                        self._sock = None
                if sock:
                    try:
                        sock.close()
                    except Exception:
                        pass

    def _handle_ws_message(self, msg: dict[str, Any]) -> None:
        mtype = str(msg.get("type", ""))
        if mtype == "registered":
            self.connected = True
            self.last_error = ""
            self._update_peers(msg.get("peers", []) or [])
            self._on_log("INFO", f"P2P 节点已上线：{self.peer_id}（信令：{self.signaling_url}）")
        elif mtype == "presence":
            self._update_peers(msg.get("peers", []) or [])
        elif mtype == "error":
            self.last_error = str(msg.get("message", "信令错误"))
            self._on_log("ERROR", f"信令拒绝：{self.last_error}")
        elif mtype in ("peer_ack", "delivery_ack", "delivery_error"):
            msg_id = str(msg.get("msg_id", ""))
            with self._ack_lock:
                waiter = self._ack_waiters.get(msg_id)
                if waiter:
                    evt, holder = waiter
                    holder.update(msg)
                    evt.set()
        elif mtype == "relay_packet":
            sender = str(msg.get("from", "")).strip()
            msg_id = str(msg.get("msg_id") or uuid.uuid4().hex)
            envelope = msg.get("envelope", {})
            try:
                if self.friends and sender not in self.friends:
                    return
                plain = decrypt_envelope(self.e2ee_passphrase, envelope)
                # Send end-to-end peer_ack ONLY AFTER receiver actually decrypted the message!
                try:
                    self._send_ws_json({"type": "peer_ack", "to": sender, "msg_id": msg_id})
                except Exception:
                    pass
                self._dispatch_decrypted(sender, plain, msg_id, "ephemeral_relay")
            except Exception as exc:
                self._on_log("ERROR", f"收到来自 {sender} 的密文但解密失败：{exc}")

    def _dispatch_decrypted(self, sender: str, plain: dict[str, Any], msg_id: str, via: str) -> None:
        if not sender:
            return
        kind = str(plain.get("kind", "text"))
        if kind in ("image", "file") and self._on_attachment:
            self._on_attachment(sender, plain, msg_id, via)
            return
        text = str(plain.get("text", "")).strip()
        if text:
            self._on_message(sender, text, msg_id, via)

    def _update_peers(self, peers: list[dict[str, Any]]) -> None:
        with self._peers_lock:
            self._online_peers = {str(p["peer_id"]): p for p in peers if p.get("peer_id")}
            snapshot = list(self._online_peers.values())
        if self._on_presence:
            self._on_presence(snapshot)

    # ---- Sending (Direct P2P first -> Ephemeral RAM Relay -> Offline Reject) ----
    def send_message(self, target_peer_id: str, text: str) -> dict[str, Any]:
        """Send an E2EE text message to an online peer. Immediately fails if peer is offline."""
        return self._send_payload(target_peer_id, {"kind": "text", "text": text, "ts": time.time()})

    def send_attachment(
        self,
        target_peer_id: str,
        filename: str,
        mime: str,
        raw_bytes: bytes,
        caption: str = "",
    ) -> dict[str, Any]:
        """Send an E2EE image/file (<= 5MB) directly or via ephemeral RAM relay."""
        if len(raw_bytes) > MAX_ATTACHMENT_BYTES:
            return {
                "ok": False,
                "code": "FILE_TOO_LARGE",
                "via": "",
                "error": f"单文件不能超过 {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB",
            }
        kind = "image" if mime.startswith("image/") else "file"
        payload = {
            "kind": kind,
            "filename": filename,
            "mime": mime or "application/octet-stream",
            "size": len(raw_bytes),
            "data_b64": base64.b64encode(raw_bytes).decode("ascii"),
            "text": caption.strip(),
            "ts": time.time(),
        }
        return self._send_payload(target_peer_id, payload, timeout=8.0)

    def _send_payload(self, target_peer_id: str, payload_obj: dict[str, Any], timeout: float = 3.5) -> dict[str, Any]:
        if not self.connected:
            return {"ok": False, "code": "SELF_OFFLINE", "via": "", "error": "本机未连接信令服务器"}

        with self._peers_lock:
            target = self._online_peers.get(target_peer_id)
        if not target:
            return {
                "ok": False,
                "code": "PEER_OFFLINE",
                "via": "",
                "error": f"对方 ({target_peer_id}) 当前离线或不在互信白名单内，P2P 模式下不暂存离线消息",
            }

        msg_id = uuid.uuid4().hex[:10]
        envelope = encrypt_envelope(self.e2ee_passphrase, payload_obj)

        # 1. Try Direct P2P first (zero cloud traffic, bypassing any system HTTP proxy!)
        target_direct = str(target.get("direct_url", "")).strip()
        if self.prefer_direct and target_direct:
            try:
                payload = json.dumps({"from": self.peer_id, "msg_id": msg_id, "envelope": envelope}).encode("utf-8")
                req = urllib.request.Request(
                    target_direct,
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                no_proxy_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with no_proxy_opener.open(req, timeout=max(1.5, timeout)) as resp:
                    if resp.status == 200:
                        return {"ok": True, "code": "OK", "via": "direct_p2p", "ack": "peer_e2e", "msg_id": msg_id}
            except Exception:
                # NAT/firewall blocked direct TCP -> fall back to ephemeral RAM relay
                pass

        # 2. Ephemeral RAM Relay fallback (still 100% E2EE, waits for real receiver peer_ack!)
        evt = threading.Event()
        holder: dict[str, Any] = {}
        with self._ack_lock:
            self._ack_waiters[msg_id] = (evt, holder)
        try:
            self._send_ws_json(
                {
                    "type": "relay_packet",
                    "to": target_peer_id,
                    "msg_id": msg_id,
                    "envelope": envelope,
                }
            )
            if not evt.wait(timeout=timeout):
                return {
                    "ok": False,
                    "code": "DELIVERY_UNCONFIRMED",
                    "via": "ephemeral_relay",
                    "error": f"{timeout} 秒内未收到对方设备确认回执（对方可能正在切网或已掉线），请稍后重发",
                }
            if holder.get("type") in ("peer_ack", "delivery_ack"):
                return {"ok": True, "code": "OK", "via": "ephemeral_relay", "ack": "peer_e2e", "msg_id": msg_id}
            return {
                "ok": False,
                "code": str(holder.get("code", "PEER_OFFLINE")),
                "via": "ephemeral_relay",
                "error": str(holder.get("message", "对方离线或不可达")),
            }
        except Exception as exc:
            return {"ok": False, "code": "ERROR", "via": "ephemeral_relay", "error": str(exc)}
        finally:
            with self._ack_lock:
                self._ack_waiters.pop(msg_id, None)
