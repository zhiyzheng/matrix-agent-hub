"""Unified CLI entrypoint for Matrix Agent Hub (Agent + Local Web Panel + Autostart installer)."""

from __future__ import annotations

import argparse
import os
import platform
import signal
import sys
import time
from pathlib import Path

from .agent import MatrixAgent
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
        plist_path = plist_dir / "com.matrix.agent.hub.plist"
        log_out = client_dir / "data" / "agent.stdout.log"
        log_err = client_dir / "data" / "agent.stderr.log"
        log_out.parent.mkdir(parents=True, exist_ok=True)
        content = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>com.matrix.agent.hub</string>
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
        print(f"停止命令：launchctl unload {plist_path}")
    elif system == "Linux":
        unit_dir = Path.home() / ".config" / "systemd" / "user"
        unit_dir.mkdir(parents=True, exist_ok=True)
        unit_path = unit_dir / "matrix-agent-hub.service"
        content = f"""[Unit]
Description=Matrix Agent Hub (Local Agent + Web Config Panel)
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
        print("启动命令：systemctl --user daemon-reload && systemctl --user enable --now matrix-agent-hub")
    else:
        bat_path = client_dir / "autostart" / "start_agent.bat"
        bat_path.parent.mkdir(parents=True, exist_ok=True)
        bat_path.write_text(
            f'@echo off\r\ncd /d "{client_dir}"\r\n"{python_bin}" "{run_script}" --config "{config_path}"\r\n',
            encoding="utf-8",
        )
        print(f"[OK] 已生成 Windows 启动脚本：{bat_path}")
        print("可将其快捷方式放入 shell:startup 实现开机自启。")


def main(argv: list[str] | None = None) -> int:
    client_dir = _default_client_dir()
    parser = argparse.ArgumentParser(description="Matrix Agent Hub — 端侧 Matrix AI 协同守护进程与本地配置台")
    parser.add_argument("--config", default=str(client_dir / "config.json"), help="config.json 路径")
    parser.add_argument("--db", default=str(client_dir / "data" / "agent.db"), help="SQLite 数据库路径")
    parser.add_argument("--port", type=int, default=0, help="覆盖本地 Web 配置台端口（默认读取配置 8787）")
    parser.add_argument("--panel-only", action="store_true", help="仅启动本地 Web 配置台，不启动 Matrix 同步")
    parser.add_argument("--agent-only", action="store_true", help="仅启动 Matrix Agent，不启动 Web 配置台")
    parser.add_argument("--scan", action="store_true", help="扫描本机已安装的 CLI 与本地模型并打印结果")
    parser.add_argument("--install-autostart", action="store_true", help="生成当前系统的开机自启配置")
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

    agent: MatrixAgent | None = None
    if not args.panel_only:
        agent = MatrixAgent(cfg_mgr, storage)
        agent.start()

    panel: WebPanelServer | None = None
    if not args.agent_only:
        host = str(cfg.get("panel", {}).get("host", "127.0.0.1"))
        port = args.port or int(cfg.get("panel", {}).get("port", 8787))
        panel = WebPanelServer(cfg_mgr, storage, agent=agent, host=host, port=port)
        actual_port = panel.start()
        print(f"[Matrix Agent Hub] 本地 Web 配置台已启动：http://{host}:{actual_port}")

    if agent:
        print(f"[Matrix Agent Hub] 端侧 Agent 已启动（配置：{config_path}）")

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
        print("\n[Matrix Agent Hub] 正在安全退出...")
        if panel:
            panel.stop()
        if agent:
            agent.stop()
        storage.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
