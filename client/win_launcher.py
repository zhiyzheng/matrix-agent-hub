#!/usr/bin/env python3
"""Standalone desktop launcher for Windows (.exe via PyInstaller) and cross-platform packaging.

Stores user data in OS-standard AppData directory so replacing the executable during upgrades
never overwrites config.json or local SQLite history.
"""

from __future__ import annotations

import argparse
import os
import platform
import signal
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

CLIENT_DIR = Path(__file__).resolve().parent
if str(CLIENT_DIR) not in sys.path:
    sys.path.insert(0, str(CLIENT_DIR))

from matrix_agent.agent import P2PAgent
from matrix_agent.config import ConfigManager
from matrix_agent.storage import Storage
from matrix_agent.web_panel import WebPanelServer


def _user_data_dir() -> Path:
    system = platform.system()
    if system == "Windows":
        base = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
        return base / "AgentLinkP2P"
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "MatrixAgentHub"
    return Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")) / "agentlink-p2p"


def _is_panel_running(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=1.0) as resp:
            return resp.status == 200
    except Exception:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="AgentLink P2P Hub Desktop Launcher")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser (for CI/headless tests)")
    args = parser.parse_args()

    panel_url = f"http://127.0.0.1:{args.port}"
    if _is_panel_running(args.port):
        if not args.no_browser:
            webbrowser.open(panel_url)
        return 0

    data_dir = _user_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    config_path = data_dir / "config.json"
    db_path = data_dir / "agent.db"

    cfg_mgr = ConfigManager(config_path)
    storage = Storage(db_path)
    agent = P2PAgent(cfg_mgr, storage)
    agent.start()

    panel = WebPanelServer(cfg_mgr, storage, agent=agent, host="127.0.0.1", port=args.port)
    actual_port = panel.start()
    if not args.no_browser:
        webbrowser.open(f"http://127.0.0.1:{actual_port}")

    stop = False

    def _sig(_s: int, _f: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _sig)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _sig)

    try:
        while not stop:
            time.sleep(0.5)
    finally:
        panel.stop()
        agent.stop()
        storage.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
