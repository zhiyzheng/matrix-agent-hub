"""SQLite persistence for pending drafts, scoped room context, audit logs, and sync state."""

from __future__ import annotations

import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any


class Storage:
    """Thread-safe SQLite store for Matrix Agent Hub."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self.attachments_dir = (
            Path(db_path).parent / "attachments" if str(db_path) != ":memory:" else Path(os.getcwd()) / ".tmp_attachments"
        )
        self._init_schema()
        if str(db_path) != ":memory:" and self.db_path.exists():
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS kv_state (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pending_drafts (
                    draft_id TEXT PRIMARY KEY,
                    room_id TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    incoming_text TEXT NOT NULL,
                    draft_text TEXT NOT NULL,
                    adapter_name TEXT NOT NULL,
                    rule_name TEXT NOT NULL DEFAULT '',
                    approval_event_id TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at REAL NOT NULL,
                    resolved_at REAL
                );

                CREATE INDEX IF NOT EXISTS idx_drafts_status ON pending_drafts(status);
                CREATE INDEX IF NOT EXISTS idx_drafts_approval_event ON pending_drafts(approval_event_id);

                CREATE TABLE IF NOT EXISTS room_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id TEXT NOT NULL,
                    event_id TEXT UNIQUE,
                    sender TEXT NOT NULL,
                    body TEXT NOT NULL,
                    is_self INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_room_messages_room ON room_messages(room_id, id DESC);

                CREATE TABLE IF NOT EXISTS audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    room_id TEXT NOT NULL DEFAULT '',
                    sender TEXT NOT NULL DEFAULT '',
                    level TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT '',
                    created_at REAL NOT NULL
                );
                """
            )
            # Seamless migration for attachment columns on existing SQLite DBs
            cols = {r["name"] for r in self._conn.execute("PRAGMA table_info(room_messages)").fetchall()}
            for col_name, col_def in (
                ("attachment_name", "TEXT NOT NULL DEFAULT ''"),
                ("attachment_mime", "TEXT NOT NULL DEFAULT ''"),
                ("attachment_size", "INTEGER NOT NULL DEFAULT 0"),
                ("attachment_file", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in cols:
                    self._conn.execute(f"ALTER TABLE room_messages ADD COLUMN {col_name} {col_def}")
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- KV State ----
    def get_state(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv_state WHERE key = ?", (key,)).fetchone()
            return str(row["value"]) if row else default

    def set_state(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO kv_state(key, value, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, time.time()),
            )
            self._conn.commit()

    # ---- Scoped Room Messages & Local Attachments (Per-Room Context Isolation) ----
    def save_attachment(self, msg_id: str, filename: str, raw_bytes: bytes) -> str:
        """Persist an E2EE-decrypted image/file strictly on the local device."""
        self.attachments_dir.mkdir(parents=True, exist_ok=True)
        safe_base = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in Path(filename).name).strip("._")
        if not safe_base:
            safe_base = "file.bin"
        stored_name = f"{msg_id}_{safe_base}"
        target = self.attachments_dir / stored_name
        target.write_bytes(raw_bytes)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        return stored_name

    def record_message(
        self,
        room_id: str,
        event_id: str,
        sender: str,
        body: str,
        is_self: bool,
        *,
        attachment_name: str = "",
        attachment_mime: str = "",
        attachment_size: int = 0,
        attachment_file: str = "",
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR IGNORE INTO room_messages(
                    room_id, event_id, sender, body, is_self, created_at,
                    attachment_name, attachment_mime, attachment_size, attachment_file
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    room_id,
                    event_id or f"local-{uuid.uuid4().hex}",
                    sender,
                    body,
                    1 if is_self else 0,
                    time.time(),
                    attachment_name,
                    attachment_mime,
                    int(attachment_size or 0),
                    attachment_file,
                ),
            )
            self._conn.commit()

    def get_room_context(self, room_id: str, limit: int = 10) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT sender, body, is_self, created_at,
                       attachment_name, attachment_mime, attachment_size, attachment_file
                FROM room_messages
                WHERE room_id = ?
                ORDER BY id DESC
                LIMIT ?
                """,
                (room_id, limit),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    # ---- Pending Drafts ----
    def create_draft(
        self,
        room_id: str,
        sender: str,
        incoming_text: str,
        draft_text: str,
        adapter_name: str,
        rule_name: str = "",
        approval_event_id: str = "",
    ) -> dict[str, Any]:
        draft_id = uuid.uuid4().hex[:6]
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO pending_drafts(
                    draft_id, room_id, sender, incoming_text, draft_text,
                    adapter_name, rule_name, approval_event_id, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    draft_id,
                    room_id,
                    sender,
                    incoming_text,
                    draft_text,
                    adapter_name,
                    rule_name,
                    approval_event_id,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_draft(draft_id)  # type: ignore[return-value]

    def set_draft_approval_event(self, draft_id: str, event_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE pending_drafts SET approval_event_id = ? WHERE draft_id = ?",
                (event_id, draft_id),
            )
            self._conn.commit()

    def get_draft(self, draft_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM pending_drafts WHERE draft_id = ?",
                (draft_id,),
            ).fetchone()
            return dict(row) if row else None

    def get_draft_by_approval_event(self, approval_event_id: str) -> dict[str, Any] | None:
        if not approval_event_id:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM pending_drafts WHERE approval_event_id = ? AND status = 'pending'",
                (approval_event_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_drafts(self, status: str = "pending", limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            if status == "all":
                rows = self._conn.execute(
                    "SELECT * FROM pending_drafts ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM pending_drafts WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            return [dict(r) for r in rows]

    def resolve_draft(self, draft_id: str, status: str, final_text: str | None = None) -> bool:
        with self._lock:
            if final_text is not None:
                cur = self._conn.execute(
                    """
                    UPDATE pending_drafts
                    SET status = ?, draft_text = ?, resolved_at = ?
                    WHERE draft_id = ? AND status = 'pending'
                    """,
                    (status, final_text, time.time(), draft_id),
                )
            else:
                cur = self._conn.execute(
                    """
                    UPDATE pending_drafts
                    SET status = ?, resolved_at = ?
                    WHERE draft_id = ? AND status = 'pending'
                    """,
                    (status, time.time(), draft_id),
                )
            self._conn.commit()
            return cur.rowcount > 0

    # ---- Audit Logs ----
    def add_audit(self, action: str, detail: str = "", room_id: str = "", sender: str = "", level: str = "") -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_logs(room_id, sender, level, action, detail, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (room_id, sender, level, action, detail, time.time()),
            )
            self._conn.commit()

    def list_audits(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
