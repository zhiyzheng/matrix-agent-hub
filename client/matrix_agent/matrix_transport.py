"""Zero-dependency Matrix Client-Server v3 HTTP transport (+ optional E2EE detection)."""

from __future__ import annotations

import importlib.util
import json
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any


def is_nio_e2e_available() -> bool:
    """Check whether optional matrix-nio[e2e] is installed."""
    return importlib.util.find_spec("nio") is not None


class MatrixError(RuntimeError):
    """Error returned by Matrix Homeserver."""

    def __init__(self, message: str, status_code: int = 0, errcode: str = "") -> None:
        super().__init__(message)
        self.status_code = status_code
        self.errcode = errcode


class MatrixHttpClient:
    """Pure-stdlib Matrix Client-Server v3 HTTP client."""

    def __init__(self, homeserver: str, access_token: str = "", timeout: float = 40.0) -> None:
        self.homeserver = homeserver.rstrip("/")
        self.access_token = access_token.strip()
        self.timeout = timeout

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        payload: dict[str, Any] | None = None,
        auth: bool = True,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        url = f"{self.homeserver}{path}"
        if params:
            query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None and v != ""})
            if query:
                url = f"{url}?{query}"

        headers = {"Accept": "application/json"}
        data: bytes | None = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if auth and self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout or self.timeout) as resp:
                raw = resp.read().decode("utf-8")
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            errcode = ""
            err_msg = err_body or str(exc)
            try:
                parsed = json.loads(err_body)
                errcode = str(parsed.get("errcode", ""))
                err_msg = str(parsed.get("error", err_msg))
            except Exception:
                pass
            raise MatrixError(f"HTTP {exc.code} ({errcode}): {err_msg}", status_code=exc.code, errcode=errcode) from exc
        except urllib.error.URLError as exc:
            raise MatrixError(f"无法连接 Homeserver ({self.homeserver}): {exc.reason}") from exc

    def login_password(
        self,
        username: str,
        password: str,
        device_display_name: str = "Matrix Agent Hub",
    ) -> dict[str, Any]:
        """Log in as a dedicated Matrix device to obtain access_token and device_id."""
        payload = {
            "type": "m.login.password",
            "identifier": {"type": "m.id.user", "user": username},
            "password": password,
            "initial_device_display_name": device_display_name,
        }
        res = self._request("POST", "/_matrix/client/v3/login", payload=payload, auth=False, timeout=20.0)
        if res.get("access_token"):
            self.access_token = str(res["access_token"])
        return res

    def whoami(self) -> dict[str, Any]:
        return self._request("GET", "/_matrix/client/v3/account/whoami", timeout=15.0)

    def sync(self, since: str = "", timeout_ms: int = 30000) -> dict[str, Any]:
        params: dict[str, Any] = {"timeout": int(timeout_ms)}
        if since:
            params["since"] = since
        http_timeout = max(15.0, (timeout_ms / 1000.0) + 15.0)
        return self._request("GET", "/_matrix/client/v3/sync", params=params, timeout=http_timeout)

    def join_room(self, room_id: str) -> dict[str, Any]:
        encoded = urllib.parse.quote(room_id, safe="")
        return self._request("POST", f"/_matrix/client/v3/rooms/{encoded}/join", payload={}, timeout=15.0)

    def create_approval_room(self, name: str = "🤖 Agent 审批台") -> str:
        payload = {
            "preset": "private_chat",
            "name": name,
            "topic": "Matrix Agent Hub 私有审批台：回复 !ok <ID> / !edit <ID> <内容> / !no <ID> / !list / !status，或直接对草稿点 👍/👎",
            "is_direct": False,
        }
        res = self._request("POST", "/_matrix/client/v3/createRoom", payload=payload, timeout=15.0)
        room_id = str(res.get("room_id", ""))
        if not room_id:
            raise MatrixError("创建审批房间失败：未返回 room_id")
        return room_id

    def send_text(self, room_id: str, body: str, txn_id: str | None = None) -> str:
        encoded = urllib.parse.quote(room_id, safe="")
        txn = txn_id or uuid.uuid4().hex
        payload = {"msgtype": "m.text", "body": body}
        res = self._request(
            "PUT",
            f"/_matrix/client/v3/rooms/{encoded}/send/m.room.message/{txn}",
            payload=payload,
            timeout=15.0,
        )
        return str(res.get("event_id", ""))

    def send_reaction(self, room_id: str, target_event_id: str, key: str = "👍") -> str:
        encoded = urllib.parse.quote(room_id, safe="")
        txn = uuid.uuid4().hex
        payload = {
            "m.relates_to": {
                "rel_type": "m.annotation",
                "event_id": target_event_id,
                "key": key,
            }
        }
        res = self._request(
            "PUT",
            f"/_matrix/client/v3/rooms/{encoded}/send/m.reaction/{txn}",
            payload=payload,
            timeout=15.0,
        )
        return str(res.get("event_id", ""))
