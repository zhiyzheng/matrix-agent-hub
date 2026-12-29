"""Unified CLI entrypoint for AgentLink P2P Hub (P2P Agent + Local Web Panel + Autostart)."""

from __future__ import annotations

import argparse
import platform
import signal
import sys
import time
from pathlib import Path

from .agent import P2PAgent
from .cli_adapters import scan_local_clis
from .config import ConfigManager
from .storage import Storage
from .web_panel import WebPanelServer


def _default_client_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def _install_autostart(client_dir: Path, config_path: Path) -> None:
    system = platform.system()
    python_bin = sys.executable
    run_script = client_dir / "run.py"

    if system == "Darwin":
        plist_dir = Path.home() / "Library" / "LaunchAgents"
        plist_dir.mkdir(parents=True, exist_ok=True)
        plist_path = plist_dir / "com.agentlink.p2p.hub.plist"
        log_out = client_dir / "data" / "agent.stdout.log"
        log_err = client_dir / "data" / "agent.stderr.log"
        log_out.parent.mkdir(parents=True, exist_ok=True)
        content = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.agentlink.p2p.hub</string>
  <key>ProgramArguments</key>
  <array>
    <string>{python_bin}</string>
    <string>{run_script}</string>
    <string>--config</string>
    <string>{config_path}</string>
  </array>
  <key>WorkingDirectory</key>
  <string>{client_dir}</string>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <true/>
  <key>StandardOutPath</key>
  <string>{log_out}</string>
  <key>StandardErrorPath</key>
  <string>{log_err}</string>
</dict>
</plist>
"""
        plist_path.write_text(content, encoding="utf-8")
        print(f"[OK] 已生成 macOS launchd 配置：{plist_path}")
        print(f"启动命令：launchctl load -w {plist_path}")
    elif system == "Linux":
        unit_dir = Path.home() / ".config" / "systemd" / "user"
        unit_dir.mkdir(parents=True, exist_ok=True)
        unit_path = unit_dir / "agentlink-p2p-hub.service"
        content = f"""[Unit]
Description=AgentLink P2P Hub (Local P2P Agent + Web Panel)
After=network-online.target

[Service]
Type=simple
WorkingDirectory={client_dir}
ExecStart={python_bin} {run_script} --config {config_path}
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
"""
        unit_path.write_text(content, encoding="utf-8")
        print(f"[OK] 已生成 Linux systemd 用户服务：{unit_path}")
        print("启动命令：systemctl --user daemon-reload && systemctl --user enable --now agentlink-p2p-hub")
    else:
        bat_path = client_dir / "autostart" / "start_agent.bat"
        bat_path.parent.mkdir(parents=True, exist_ok=True)
        bat_path.write_text(
            f'@echo off\r\ncd /d "{client_dir}"\r\n"{python_bin}" "{run_script}" --config "{config_path}"\r\n',
            encoding="utf-8",
        )
        print(f"[OK] 已生成 Windows 启动脚本：{bat_path}")


def main(argv: list[str] | None = None) -> int:
    client_dir = _default_client_dir()
    parser = argparse.ArgumentParser(description="AgentLink P2P Hub — 端到端加密聊天与本机 AI 协同控制台")
    parser.add_argument("--config", default=str(client_dir / "config.json"), help="config.json 路径")
    parser.add_argument("--db", default=str(client_dir / "data" / "agent.db"), help="本机 SQLite 路径")
    parser.add_argument("--port", type=int, default=0, help="覆盖本地 Web 面板端口（默认 8787）")
    parser.add_argument("--panel-only", action="store_true", help="仅启动本地 Web 配置台")
    parser.add_argument("--agent-only", action="store_true", help="仅启动 P2P Agent")
    parser.add_argument("--scan", action="store_true", help="扫描本机已安装的 CLI 与本地模型")
    parser.add_argument("--install-autostart", action="store_true", help="生成开机自启配置")
    args = parser.parse_args(argv)

    config_path = Path(args.config).resolve()
    cfg_mgr = ConfigManager(config_path, example_path=client_dir / "config.example.json")

    if args.scan:
        items = scan_local_clis(cfg_mgr.get())
        print(f"扫描完成，共检测 {len(items)} 项：")
        for it in items:
            icon = "🟢" if it["status"] == "ready" else ("🟡" if it["status"] == "installed" else "🔴")
            print(f"  {icon} {it['name']:<16} | {it['display_name']:<24} | {it['path'] or '未安装'} {it['version']}")
        return 0

    if args.install_autostart:
        _install_autostart(client_dir, config_path)
        return 0

    storage = Storage(Path(args.db).resolve())
    cfg = cfg_mgr.get()

    agent: P2PAgent | None = None
    if not args.panel_only:
        agent = P2PAgent(cfg_mgr, storage)
        agent.start()

    panel: WebPanelServer | None = None
    if not args.agent_only:
        host = str(cfg.get("panel", {}).get("host", "127.0.0.1"))
        port = args.port or int(cfg.get("panel", {}).get("port", 8787))
        panel = WebPanelServer(cfg_mgr, storage, agent=agent, host=host, port=port)
        actual_port = panel.start()
        print(f"[AgentLink P2P Hub] 本地控制台已启动：http://{host}:{actual_port}")

    stop = False

    def _handle_sig(_signum: int, _frame: object) -> None:
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    try:
        while not stop:
            time.sleep(0.5)
    finally:
        print("\n[AgentLink P2P Hub] 正在安全退出...")
        if panel:
            panel.stop()
        if agent:
            agent.stop()
        storage.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
