"""Configuration management with atomic writes, chmod 600, and hot-reload support (P2P Edition)."""

from __future__ import annotations

import copy
import json
import os
import secrets
import socket
import tempfile
from pathlib import Path
from typing import Any


def _default_base_name() -> str:
    host = socket.gethostname().split(".")[0].lower()
    clean = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in host).strip("-")
    return clean or "node"


def generate_user_code() -> str:
    """Generate a unique 6-character hex user code to prevent display-name collisions."""
    return secrets.token_hex(3)


def format_unique_peer_id(name_or_id: str, user_code: str) -> str:
    raw = name_or_id.strip()
    if "#" in raw:
        base, code = raw.rsplit("#", 1)
        base = base.strip() or _default_base_name()
        code = code.strip().lower() or user_code
        return f"{base}#{code}"
    base = raw or _default_base_name()
    return f"{base}#{user_code}"


DEFAULT_CONFIG: dict[str, Any] = {
    "p2p": {
        "signaling_url": "wss://ai-biao.com/p2p/ws",
        "update_manifest_url": "",
        "network_token": "",
        "user_code": "",
        "peer_id": "",
        "display_name": "",
        "e2ee_passphrase": "",
        "friends": [],
        "direct_port": 0,
        "prefer_direct": True,
    },
    "policy": {
        "default_level": "L2",
        "debounce_seconds": 6,
        "context_messages": 10,
        "auto_reply_cooldown_seconds": 30,
        "urgent_keywords_escalate_to_L1": [
            "转钱",
            "借钱",
            "验证码",
            "密码",
            "合同",
            "报警",
            "银行卡",
            "身份证",
        ],
        "sender_overrides": {},
        "rules": [],
        "reply_prefix": "",
    },
    "cli": {
        "active_adapter": "echo",
        "timeout_seconds": 60,
        "system_prompt": (
            "你是用户的个人通信助手。请基于收到的对话上下文，用简洁、自然、礼貌的中文拟定回复。"
            "不要编造你不知道的事实，不要泄露其他联系人的信息。"
        ),
        "adapters": {
            "echo": {
                "display_name": "Echo (本地模拟测试)",
                "command": [
                    "python3",
                    "-c",
                    (
                        "import sys; msg = sys.stdin.read().strip(); "
                        "lines = [l.strip() for l in msg.splitlines() if l.strip()]; "
                        "hit = [l[3:].strip() for l in lines if l.startswith('内容:')]; "
                        "text = hit[-1] if hit else (lines[-1] if lines else msg); "
                        "print(f'[本地模拟回复] 已收到：{text}')"
                    ),
                ],
                "input_mode": "stdin",
                "sandbox": True,
            }
        },
    },
    "panel": {
        "host": "127.0.0.1",
        "port": 8787,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict) and k not in ("adapters", "sender_overrides"):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


class ConfigManager:
    """Loads, validates, persists, and hot-reloads config.json."""

    def __init__(self, config_path: Path, example_path: Path | None = None) -> None:
        self.config_path = Path(config_path)
        self.example_path = Path(example_path) if example_path else self.config_path.parent / "config.example.json"
        self._mtime: float = 0.0
        self._cache: dict[str, Any] = self.load()

    def load(self) -> dict[str, Any]:
        source = self.config_path if self.config_path.exists() else self.example_path
        raw: dict[str, Any] = {}
        if source.exists():
            with source.open("r", encoding="utf-8") as f:
                raw = json.load(f)
            if source == self.config_path:
                self._mtime = self.config_path.stat().st_mtime
        merged = _deep_merge(DEFAULT_CONFIG, raw)
        # Ensure persistent unique user_code & peer_id (<name>#<code>) to avoid name collisions
        p2p = merged["p2p"]
        code = str(p2p.get("user_code", "")).strip().lower()
        existing_pid = str(p2p.get("peer_id", "")).strip()
        if not code:
            if "#" in existing_pid:
                code = existing_pid.rsplit("#", 1)[1].strip().lower() or generate_user_code()
            else:
                code = generate_user_code()
            p2p["user_code"] = code
        if not existing_pid:
            base = str(p2p.get("display_name", "")).strip() or _default_base_name()
            p2p["peer_id"] = format_unique_peer_id(base, code)
        if not str(p2p.get("display_name", "")).strip():
            p2p["display_name"] = p2p["peer_id"].split("#", 1)[0]
        if not merged["cli"].get("adapters"):
            merged["cli"]["adapters"] = copy.deepcopy(DEFAULT_CONFIG["cli"]["adapters"])
        self._cache = merged
        return copy.deepcopy(merged)

    def get(self, reload_if_changed: bool = True) -> dict[str, Any]:
        if reload_if_changed and self.config_path.exists():
            try:
                mtime = self.config_path.stat().st_mtime
                if mtime != self._mtime:
                    return self.load()
            except OSError:
                pass
        return copy.deepcopy(self._cache)

    def save(self, data: dict[str, Any]) -> dict[str, Any]:
        merged = _deep_merge(DEFAULT_CONFIG, data)
        host = str(merged.get("panel", {}).get("host", "127.0.0.1")).strip()
        if host not in ("127.0.0.1", "localhost", "::1"):
            merged["panel"]["host"] = "127.0.0.1"

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".config_", suffix=".json", dir=str(self.config_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(merged, f, ensure_ascii=False, indent=2)
                f.write("\n")
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
            os.replace(tmp_name, self.config_path)
        finally:
            if os.path.exists(tmp_name):
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass

        self._mtime = self.config_path.stat().st_mtime
        self._cache = merged
        return copy.deepcopy(merged)
