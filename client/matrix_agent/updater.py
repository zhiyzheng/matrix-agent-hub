"""Auto-update checker & downloader (supports JD Cloud mirror + GitHub Releases, zero config loss)."""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from . import __version__
from .p2p_transport import build_ssl_context


def parse_version(ver: str) -> tuple[int, ...]:
    clean = ver.strip().lstrip("vV")
    parts = []
    for seg in clean.split("."):
        num = "".join(ch for ch in seg if ch.isdigit())
        parts.append(int(num) if num else 0)
    return tuple(parts) or (0,)


def derive_manifest_url(signaling_url: str, override_url: str = "") -> str:
    if override_url.strip():
        return override_url.strip()
    if not signaling_url.strip():
        return "https://ai-biao.com/p2p/releases/latest.json"
    parsed = urllib.parse.urlparse(signaling_url)
    scheme = "https" if parsed.scheme == "wss" else "http"
    host = parsed.netloc or "ai-biao.com"
    base_path = parsed.path.rsplit("/ws", 1)[0].rstrip("/")
    return f"{scheme}://{host}{base_path}/releases/latest.json"


def check_for_update(signaling_url: str, manifest_url: str = "", timeout: float = 5.0) -> dict[str, Any]:
    url = derive_manifest_url(signaling_url, manifest_url)
    try:
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": f"AgentLinkP2P/{__version__}"})
        with urllib.request.urlopen(req, timeout=timeout, context=build_ssl_context()) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        latest = str(data.get("version", "")).strip()
        has_update = bool(latest) and parse_version(latest) > parse_version(__version__)
        sys_name = platform.system()
        download_url = str(data.get("windows_url" if sys_name == "Windows" else "macos_url", "")).strip()
        return {
            "ok": True,
            "current_version": __version__,
            "latest_version": latest or __version__,
            "has_update": has_update,
            "notes": str(data.get("notes", "")),
            "download_url": download_url,
            "manifest_url": url,
            "platform": sys_name,
        }
    except Exception as exc:
        return {
            "ok": False,
            "current_version": __version__,
            "latest_version": __version__,
            "has_update": False,
            "error": f"检查更新失败：{exc}",
            "manifest_url": url,
            "platform": platform.system(),
        }


def download_and_launch_update(download_url: str, latest_version: str) -> dict[str, Any]:
    """Download the new installer to ~/Downloads and launch it (or self-replace on Windows EXE)."""
    if not download_url.strip():
        return {"ok": False, "error": "缺少下载地址"}

    downloads_dir = Path.home() / "Downloads"
    downloads_dir.mkdir(parents=True, exist_ok=True)
    parsed = urllib.parse.urlparse(download_url)
    base_name = Path(parsed.path).name or f"AgentLink-P2P-{latest_version}"
    target_path = downloads_dir / base_name

    try:
        req = urllib.request.Request(download_url, headers={"User-Agent": f"AgentLinkP2P/{__version__}"})
        with urllib.request.urlopen(req, timeout=60.0, context=build_ssl_context()) as resp, target_path.open("wb") as out:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                out.write(chunk)
        size = target_path.stat().st_size
        if size < 1024:
            return {"ok": False, "error": "下载文件异常（体积过小）"}

        sys_name = platform.system()
        if sys_name == "Darwin" and target_path.suffix.lower() == ".dmg":
            subprocess.Popen(["open", str(target_path)])
            return {
                "ok": True,
                "path": str(target_path),
                "message": f"已下载新版安装包 ({size // 1024} KB) 并自动打开，请将应用拖入「应用程序」覆盖即可（配置不会丢失）。",
            }
        if sys_name == "Windows" and target_path.suffix.lower() == ".exe":
            if getattr(sys, "frozen", False):
                # Self-replace running Windows EXE cleanly via helper .bat
                current_exe = Path(sys.executable)
                bat_path = downloads_dir / "agentlink_update.bat"
                bat_content = (
                    "@echo off\r\n"
                    "timeout /t 2 /nobreak >nul\r\n"
                    f'copy /y "{target_path}" "{current_exe}" >nul\r\n'
                    f'start "" "{current_exe}"\r\n'
                    'del "%~f0"\r\n'
                )
                bat_path.write_text(bat_content, encoding="utf-8")
                subprocess.Popen(["cmd", "/c", str(bat_path)], creationflags=0x08000000)
                return {
                    "ok": True,
                    "path": str(target_path),
                    "should_exit": True,
                    "message": "已下载新版 EXE，正在自动替换并重启新版本...",
                }
            return {
                "ok": True,
                "path": str(target_path),
                "message": f"已下载新版 Windows 程序到：{target_path}，直接双击运行即可。",
            }
        return {"ok": True, "path": str(target_path), "message": f"已下载更新包到：{target_path}"}
    except Exception as exc:
        return {"ok": False, "error": f"下载更新失败：{exc}"}
