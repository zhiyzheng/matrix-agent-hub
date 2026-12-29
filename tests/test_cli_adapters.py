"""Unit tests for local CLI scanning, command injection defense, ANSI stripping, and HTTP adapters."""

from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))

from matrix_agent.cli_adapters import invoke_adapter, scan_local_clis, strip_ansi
from matrix_agent.config import DEFAULT_CONFIG


class TestCliAdapters(unittest.TestCase):
    def test_strip_ansi(self) -> None:
        raw = "\x1b[32m你好\x1b[0m \x1b[1;34m世界\x1b[0m\n"
        self.assertEqual(strip_ansi(raw), "你好 世界")

    def test_scan_local_clis_finds_echo(self) -> None:
        items = scan_local_clis(DEFAULT_CONFIG)
        names = {it["name"]: it for it in items}
        self.assertIn("echo", names)
        self.assertTrue(names["echo"]["installed"])
        self.assertEqual(names["echo"]["status"], "ready")

    def test_echo_adapter_and_shell_injection_defense(self) -> None:
        echo_cfg = DEFAULT_CONFIG["cli"]["adapters"]["echo"]
        # Shell metacharacters must be treated strictly as literal text (shell=False)
        malicious = "你好; echo INJECTED_PWNED && touch /tmp/should_not_exist_matrix_test"
        res = invoke_adapter(echo_cfg, malicious, timeout_seconds=10)
        self.assertTrue(res["ok"], res)
        self.assertIn("你好; echo INJECTED_PWNED", res["output"])
        self.assertFalse(Path("/tmp/should_not_exist_matrix_test").exists())

    def test_arg_mode_sandbox_and_timeout(self) -> None:
        adapter_cfg = {
            "command": ["python3", "-c", "import sys; print('ARG:' + sys.argv[1])", "{prompt}"],
            "input_mode": "arg",
        }
        res = invoke_adapter(adapter_cfg, "测试参数 $(whoami)", timeout_seconds=10)
        self.assertTrue(res["ok"], res)
        # $(whoami) must NOT be expanded by a shell
        self.assertEqual(res["output"], "ARG:测试参数 $(whoami)")

        slow_cfg = {
            "command": ["python3", "-c", "import time; time.sleep(5)"],
            "input_mode": "stdin",
        }
        t_res = invoke_adapter(slow_cfg, "hi", timeout_seconds=1)
        self.assertFalse(t_res["ok"])
        self.assertEqual(t_res["status"], "timeout")

    def test_http_ollama_and_openai_adapters(self) -> None:
        class MockLLMHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8"))
                if self.path == "/api/chat":
                    resp = {"message": {"role": "assistant", "content": f"ollama-ok:{body['model']}"}}
                else:
                    resp = {"choices": [{"message": {"role": "assistant", "content": f"openai-ok:{body['model']}"}}]}
                raw = json.dumps(resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        server = HTTPServer(("127.0.0.1", 0), MockLLMHandler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            r1 = invoke_adapter(
                {"input_mode": "http_ollama", "endpoint": f"http://127.0.0.1:{port}/api/chat", "model": "qwen2.5:7b"},
                "你好",
                timeout_seconds=5,
            )
            self.assertTrue(r1["ok"], r1)
            self.assertEqual(r1["output"], "ollama-ok:qwen2.5:7b")

            r2 = invoke_adapter(
                {"input_mode": "http_openai", "endpoint": f"http://127.0.0.1:{port}/v1/chat/completions", "model": "gpt-test"},
                "你好",
                timeout_seconds=5,
            )
            self.assertTrue(r2["ok"], r2)
            self.assertEqual(r2["output"], "openai-ok:gpt-test")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
