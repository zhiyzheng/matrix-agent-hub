"""Core Matrix Agent runtime: debounce, human takeover, 4-level policy, approval room, and CLI dispatch."""

from __future__ import annotations

import collections
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from .cli_adapters import build_prompt_payload, invoke_adapter
from .config import ConfigManager
from .matrix_transport import MatrixError, MatrixHttpClient, is_nio_e2e_available
from .policy import PolicyEngine
from .storage import Storage

APPROVE_REACTIONS = {"👍", "👍️", "👍🏻", "👍🏼", "👍🏽", "👍🏾", "👍🏿", "✅", "👌"}
REJECT_REACTIONS = {"👎", "👎️", "❌", "🚫"}


@dataclass
class _DebounceBatch:
    room_id: str
    sender: str
    messages: list[str] = field(default_factory=list)
    timer: threading.Timer | None = None


class MatrixAgent:
    """Background Matrix Agent engine with debounce, SQLite drafts, and hot-reloaded config."""

    def __init__(self, config_manager: ConfigManager, storage: Storage) -> None:
        self.config_manager = config_manager
        self.storage = storage
        self.policy = PolicyEngine()

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._client: MatrixHttpClient | None = None
        self._client_lock = threading.RLock()

        # Debounce buffers keyed by room_id
        self._debounce_lock = threading.RLock()
        self._batches: dict[str, _DebounceBatch] = {}

        # Track event_ids sent by this agent so we don't mistake them for manual user takeover
        self._agent_sent_events: collections.deque[str] = collections.deque(maxlen=500)
        self._encrypted_warned_rooms: set[str] = set()

        # Live runtime telemetry for Web Panel
        self._logs_lock = threading.RLock()
        self._logs: collections.deque[dict[str, Any]] = collections.deque(maxlen=300)
        self._state: dict[str, Any] = {
            "running": False,
            "connected": False,
            "user_id": "",
            "device_id": "",
            "approval_room_id": "",
            "e2e_library_installed": is_nio_e2e_available(),
            "last_sync_at": 0.0,
            "last_error": "",
        }

    # ---- Logging & Status ----
    def log(self, level: str, message: str, *, room_id: str = "", sender: str = "") -> None:
        entry = {
            "ts": time.time(),
            "level": level.upper(),
            "message": message,
            "room_id": room_id,
            "sender": sender,
        }
        with self._logs_lock:
            self._logs.append(entry)

    def get_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._logs_lock:
            items = list(self._logs)
        return items[-limit:]

    def get_status(self) -> dict[str, Any]:
        cfg = self.config_manager.get()
        pending = self.storage.list_drafts(status="pending", limit=200)
        return {
            **self._state,
            "homeserver": cfg.get("matrix", {}).get("homeserver", ""),
            "active_adapter": cfg.get("cli", {}).get("active_adapter", ""),
            "default_level": cfg.get("policy", {}).get("default_level", "L2"),
            "pending_drafts_count": len(pending),
        }

    # ---- Lifecycle ----
    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._state["running"] = True
        self._thread = threading.Thread(target=self._run_loop, name="matrix-agent-sync", daemon=True)
        self._thread.start()
        self.log("INFO", "Matrix Agent 后台引擎已启动")

    def stop(self) -> None:
        self._stop_event.set()
        self._state["running"] = False
        self._state["connected"] = False
        with self._debounce_lock:
            for batch in self._batches.values():
                if batch.timer:
                    batch.timer.cancel()
            self._batches.clear()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self.log("INFO", "Matrix Agent 已停止")

    def _get_or_refresh_client(self, cfg: dict[str, Any]) -> MatrixHttpClient | None:
        m_cfg = cfg.get("matrix", {})
        homeserver = str(m_cfg.get("homeserver", "")).strip()
        token = str(m_cfg.get("access_token", "")).strip()
        if not homeserver or not token or token == "REPLACE_WITH_YOUR_ACCESS_TOKEN":
            return None
        with self._client_lock:
            if (
                self._client is None
                or self._client.homeserver != homeserver.rstrip("/")
                or self._client.access_token != token
            ):
                self._client = MatrixHttpClient(homeserver, token)
            return self._client

    def _ensure_initialized(self, cfg: dict[str, Any], client: MatrixHttpClient) -> tuple[str, str]:
        """Verify whoami and ensure approval room exists."""
        who = client.whoami()
        user_id = str(who.get("user_id") or cfg.get("matrix", {}).get("user_id", "")).strip()
        device_id = str(who.get("device_id") or cfg.get("matrix", {}).get("device_id", "")).strip()
        self._state["user_id"] = user_id
        self._state["device_id"] = device_id

        approval_room_id = (
            str(cfg.get("matrix", {}).get("approval_room_id", "")).strip()
            or self.storage.get_state("approval_room_id", "")
        )
        if not approval_room_id:
            approval_room_id = client.create_approval_room()
            self.storage.set_state("approval_room_id", approval_room_id)
            # Persist back to config.json so Web Panel shows it immediately
            cfg["matrix"]["approval_room_id"] = approval_room_id
            if user_id:
                cfg["matrix"]["user_id"] = user_id
            if device_id:
                cfg["matrix"]["device_id"] = device_id
            self.config_manager.save(cfg)
            self.log("INFO", f"已自动创建私有审批台房间：{approval_room_id}")

        self._state["approval_room_id"] = approval_room_id
        return user_id, approval_room_id

    def _run_loop(self) -> None:
        backoff = 1.0
        initialized_token = ""
        since = self.storage.get_state("sync_since", "")

        while not self._stop_event.is_set():
            cfg = self.config_manager.get()
            client = self._get_or_refresh_client(cfg)
            if client is None:
                self._state["connected"] = False
                self._state["last_error"] = "尚未配置有效的 Matrix Access Token（请在 Web 配置台登录）"
                self._stop_event.wait(2.0)
                continue

            try:
                if initialized_token != client.access_token:
                    user_id, approval_room_id = self._ensure_initialized(cfg, client)
                    initialized_token = client.access_token
                    self._state["connected"] = True
                    self._state["last_error"] = ""
                    self.log("INFO", f"Matrix 已连接：{user_id}（审批台：{approval_room_id}）")

                    # Initial sync without cursor: skip historical backlog to prevent spam!
                    if not since:
                        initial = client.sync(since="", timeout_ms=0)
                        since = str(initial.get("next_batch", ""))
                        if since:
                            self.storage.set_state("sync_since", since)
                        self.log("INFO", "首次同步已完成，已跳过历史旧消息，开始实时监听")

                sync_timeout_ms = int(cfg.get("matrix", {}).get("sync_timeout_ms", 30000) or 30000)
                data = client.sync(since=since, timeout_ms=sync_timeout_ms)
                next_batch = str(data.get("next_batch", ""))
                if next_batch:
                    since = next_batch
                    self.storage.set_state("sync_since", since)

                self._state["connected"] = True
                self._state["last_sync_at"] = time.time()
                self._state["last_error"] = ""
                backoff = 1.0

                self.process_sync_response(data, cfg, client)

            except MatrixError as exc:
                self._state["connected"] = False
                self._state["last_error"] = str(exc)
                self.log("ERROR", f"Matrix 同步异常：{exc}")
                self._stop_event.wait(min(backoff, 30.0))
                backoff = min(backoff * 2.0, 30.0)
            except Exception as exc:
                self._state["connected"] = False
                self._state["last_error"] = str(exc)
                self.log("ERROR", f"Agent 循环异常：{exc}")
                self._stop_event.wait(min(backoff, 30.0))
                backoff = min(backoff * 2.0, 30.0)

    # ---- Sync Event Handling ----
    def process_sync_response(self, data: dict[str, Any], cfg: dict[str, Any], client: MatrixHttpClient) -> None:
        rooms = data.get("rooms", {}) or {}
        my_user_id = self._state.get("user_id") or str(cfg.get("matrix", {}).get("user_id", ""))
        approval_room_id = self._state.get("approval_room_id") or str(cfg.get("matrix", {}).get("approval_room_id", ""))

        # 1. Auto-join invites
        if cfg.get("matrix", {}).get("auto_join_invites", True):
            for room_id in (rooms.get("invite", {}) or {}).keys():
                try:
                    client.join_room(room_id)
                    self.log("INFO", f"已自动接受房间邀请：{room_id}", room_id=room_id)
                except Exception as exc:
                    self.log("ERROR", f"接受邀请失败 ({room_id}): {exc}", room_id=room_id)

        # 2. Joined room timeline events
        for room_id, room_data in (rooms.get("join", {}) or {}).items():
            events = (room_data.get("timeline", {}) or {}).get("events", []) or []
            for ev in events:
                ev_type = str(ev.get("type", ""))
                sender = str(ev.get("sender", ""))
                event_id = str(ev.get("event_id", ""))
                content = ev.get("content", {}) or {}

                # Reaction approval in approval room
                if room_id == approval_room_id and ev_type == "m.reaction" and sender == my_user_id:
                    self._handle_approval_reaction(content, client)
                    continue

                # Encrypted event notification
                if ev_type == "m.room.encrypted" and room_id != approval_room_id and sender != my_user_id:
                    self._handle_encrypted_notice(room_id, approval_room_id, client)
                    continue

                if ev_type != "m.room.message":
                    continue
                if content.get("msgtype") != "m.text":
                    continue

                body = str(content.get("body", "")).strip()
                if not body:
                    continue

                # Commands inside private approval room
                if room_id == approval_room_id:
                    if sender == my_user_id and event_id not in self._agent_sent_events:
                        self._handle_approval_command(body, approval_room_id, client)
                    continue

                # Normal room: record scoped message history
                is_self = sender == my_user_id
                self.storage.record_message(room_id, event_id, sender, body, is_self=is_self)

                if is_self:
                    # If user manually replied on phone/desktop during debounce window -> cancel AI draft!
                    if event_id not in self._agent_sent_events:
                        self._cancel_debounce_for_human_takeover(room_id)
                    continue

                # Incoming message from another user -> enqueue into debounce window
                self._enqueue_incoming(room_id, sender, body, cfg)

    def _handle_encrypted_notice(self, room_id: str, approval_room_id: str, client: MatrixHttpClient) -> None:
        if room_id in self._encrypted_warned_rooms:
            return
        self._encrypted_warned_rooms.add(room_id)
        msg = (
            f"⚠️ 收到来自加密房间 {room_id} 的 E2EE 消息，当前运行在零依赖明文模式无法解密。\n"
            "如需端到端加密支持，请安装可选依赖：`uv pip install '.[e2e]'` 并在配置台启用 E2EE，"
            "或在测试房间关闭加密。"
        )
        self.log("WARN", msg, room_id=room_id)
        if approval_room_id:
            try:
                ev_id = client.send_text(approval_room_id, msg)
                if ev_id:
                    self._agent_sent_events.append(ev_id)
            except Exception:
                pass

    # ---- Debounce & Human Takeover ----
    def _cancel_debounce_for_human_takeover(self, room_id: str) -> None:
        with self._debounce_lock:
            batch = self._batches.pop(room_id, None)
            if batch and batch.timer:
                batch.timer.cancel()
                self.log("INFO", f"检测到你已在房间 {room_id} 亲自回复，已自动取消 AI 拟稿", room_id=room_id)
                self.storage.add_audit("human_takeover", "用户已在防抖期内亲自回复，取消 AI 触发", room_id=room_id)

    def _enqueue_incoming(self, room_id: str, sender: str, text: str, cfg: dict[str, Any]) -> None:
        debounce_sec = float(cfg.get("policy", {}).get("debounce_seconds", 6) or 0)

        # Urgent keywords bypass debounce immediately so L1 escalation is instant and audited
        quick_check = self.policy.evaluate(cfg, sender, room_id, text, dry_run=True)
        if quick_check.matched_keyword or debounce_sec <= 0:
            self._process_aggregated_turn(room_id, sender, text)
            return

        with self._debounce_lock:
            batch = self._batches.get(room_id)
            if batch and batch.sender == sender:
                if batch.timer:
                    batch.timer.cancel()
                batch.messages.append(text)
            else:
                if batch and batch.timer:
                    batch.timer.cancel()
                batch = _DebounceBatch(room_id=room_id, sender=sender, messages=[text])
                self._batches[room_id] = batch

            timer = threading.Timer(debounce_sec, self._flush_debounce, args=(room_id,))
            timer.daemon = True
            batch.timer = timer
            timer.start()

    def _flush_debounce(self, room_id: str) -> None:
        with self._debounce_lock:
            batch = self._batches.pop(room_id, None)
        if not batch or not batch.messages:
            return
        combined = "\n".join(batch.messages)
        self._process_aggregated_turn(batch.room_id, batch.sender, combined)

    # ---- Policy Evaluation & CLI Dispatch ----
    def _process_aggregated_turn(self, room_id: str, sender: str, combined_text: str) -> None:
        cfg = self.config_manager.get()
        client = self._get_or_refresh_client(cfg)
        if client is None:
            return

        decision = self.policy.evaluate(cfg, sender, room_id, combined_text, dry_run=False)
        self.log("INFO", f"[{decision.level}] {sender} @ {room_id} -> {decision.reason}", room_id=room_id, sender=sender)

        if decision.level == "L0":
            self.storage.add_audit("L0_silent", decision.reason, room_id=room_id, sender=sender, level="L0")
            return

        if decision.level == "L1":
            self.storage.add_audit("L1_escalate", decision.reason, room_id=room_id, sender=sender, level="L1")
            return

        # L2 or L3: invoke local CLI adapter with scoped room context
        adapters = cfg.get("cli", {}).get("adapters", {}) or {}
        adapter_name = decision.adapter or str(cfg.get("cli", {}).get("active_adapter", "echo"))
        adapter_cfg = adapters.get(adapter_name)
        if not isinstance(adapter_cfg, dict):
            err = f"未找到 CLI 适配器「{adapter_name}」，无法生成回复"
            self.log("ERROR", err, room_id=room_id, sender=sender)
            self.storage.add_audit("cli_missing", err, room_id=room_id, sender=sender, level=decision.level)
            return

        ctx_limit = int(cfg.get("policy", {}).get("context_messages", 10) or 10)
        context = self.storage.get_room_context(room_id, limit=ctx_limit)
        prompt = build_prompt_payload(decision.system_prompt, sender, combined_text, context_messages=context)
        timeout_sec = int(cfg.get("cli", {}).get("timeout_seconds", 60) or 60)

        result = invoke_adapter(
            adapter_cfg,
            prompt,
            system_prompt=decision.system_prompt,
            timeout_seconds=timeout_sec,
        )
        if not result.get("ok"):
            err = f"CLI ({adapter_name}) 调用失败：{result.get('error', '未知错误')}"
            self.log("ERROR", err, room_id=room_id, sender=sender)
            self.storage.add_audit("cli_error", err, room_id=room_id, sender=sender, level=decision.level)
            return

        reply_text = str(result["output"]).strip()
        prefix = str(cfg.get("policy", {}).get("reply_prefix", ""))
        if prefix:
            reply_text = f"{prefix}{reply_text}"

        approval_room_id = self._state.get("approval_room_id") or str(cfg.get("matrix", {}).get("approval_room_id", ""))

        if decision.level == "L3":
            ev_id = client.send_text(room_id, reply_text)
            if ev_id:
                self._agent_sent_events.append(ev_id)
            self.policy.record_auto_reply(room_id)
            self.storage.record_message(room_id, ev_id, self._state.get("user_id", "me"), reply_text, is_self=True)
            self.storage.add_audit(
                "L3_auto_replied",
                f"adapter={adapter_name}, elapsed={result['elapsed_ms']}ms, reply={reply_text[:120]}",
                room_id=room_id,
                sender=sender,
                level="L3",
            )
            if approval_room_id:
                audit_msg = (
                    f"⚡ [L3 自动已复] {sender} ({room_id})\n"
                    f"• 收到：{combined_text}\n"
                    f"• 已发：{reply_text}\n"
                    f"• 模型：{adapter_name} ({result['elapsed_ms']}ms)"
                )
                try:
                    a_ev = client.send_text(approval_room_id, audit_msg)
                    if a_ev:
                        self._agent_sent_events.append(a_ev)
                except Exception:
                    pass
            return

        # L2: Save draft to SQLite and push to approval room
        draft = self.storage.create_draft(
            room_id=room_id,
            sender=sender,
            incoming_text=combined_text,
            draft_text=reply_text,
            adapter_name=adapter_name,
            rule_name=decision.rule_name,
        )
        self.storage.add_audit(
            "L2_draft_created",
            f"draft_id={draft['draft_id']}, adapter={adapter_name}, reason={decision.reason}",
            room_id=room_id,
            sender=sender,
            level="L2",
        )
        if approval_room_id:
            card = (
                f"📝 [待审批 #{draft['draft_id']}] 来自 {sender}\n"
                f"• 房间：{room_id}\n"
                f"• 收到：{combined_text}\n"
                f"• 拟复：{reply_text}\n"
                f"• 来源：{adapter_name} ({result['elapsed_ms']}ms) | {decision.reason}\n"
                f"---\n"
                f"快捷操作：点 👍 直接发送 / 点 👎 忽略\n"
                f"或回复：!ok {draft['draft_id']} | !edit {draft['draft_id']} 新内容 | !no {draft['draft_id']}"
            )
            try:
                approval_ev_id = client.send_text(approval_room_id, card)
                if approval_ev_id:
                    self._agent_sent_events.append(approval_ev_id)
                    self.storage.set_draft_approval_event(draft["draft_id"], approval_ev_id)
            except Exception as exc:
                self.log("ERROR", f"推送审批草稿失败：{exc}", room_id=approval_room_id)

    # ---- Approval Actions (usable by both Matrix approval room & Web Panel) ----
    def approve_draft(self, draft_id: str, edited_text: str | None = None) -> tuple[bool, str]:
        draft = self.storage.get_draft(draft_id)
        if not draft or draft["status"] != "pending":
            return False, f"未找到待审批草稿 #{draft_id}"

        cfg = self.config_manager.get()
        client = self._get_or_refresh_client(cfg)
        if client is None:
            return False, "Matrix 未连接，无法发送"

        final_text = edited_text.strip() if edited_text is not None and edited_text.strip() else draft["draft_text"]
        ev_id = client.send_text(draft["room_id"], final_text)
        if ev_id:
            self._agent_sent_events.append(ev_id)
        self.storage.record_message(draft["room_id"], ev_id, self._state.get("user_id", "me"), final_text, is_self=True)
        self.storage.resolve_draft(draft_id, "approved", final_text=final_text)
        self.storage.add_audit(
            "L2_approved",
            f"draft_id={draft_id}, text={final_text[:120]}",
            room_id=draft["room_id"],
            sender=draft["sender"],
            level="L2",
        )
        self.log("INFO", f"已批准并发送草稿 #{draft_id} -> {draft['room_id']}", room_id=draft["room_id"])
        return True, f"✅ 已发送草稿 #{draft_id} 给 {draft['sender']}：{final_text}"

    def reject_draft(self, draft_id: str) -> tuple[bool, str]:
        ok = self.storage.resolve_draft(draft_id, "rejected")
        if not ok:
            return False, f"未找到待审批草稿 #{draft_id}"
        self.storage.add_audit("L2_rejected", f"draft_id={draft_id}", level="L2")
        self.log("INFO", f"已忽略草稿 #{draft_id}")
        return True, f"🗑️ 已忽略草稿 #{draft_id}"

    def _handle_approval_reaction(self, content: dict[str, Any], client: MatrixHttpClient) -> None:
        rel = content.get("m.relates_to", {}) or {}
        if rel.get("rel_type") != "m.annotation":
            return
        target_ev = str(rel.get("event_id", ""))
        key = str(rel.get("key", "")).strip()
        draft = self.storage.get_draft_by_approval_event(target_ev)
        if not draft:
            return

        approval_room_id = self._state.get("approval_room_id", "")
        if key in APPROVE_REACTIONS:
            _, feedback = self.approve_draft(draft["draft_id"])
            if approval_room_id:
                ev = client.send_text(approval_room_id, feedback)
                if ev:
                    self._agent_sent_events.append(ev)
        elif key in REJECT_REACTIONS:
            _, feedback = self.reject_draft(draft["draft_id"])
            if approval_room_id:
                ev = client.send_text(approval_room_id, feedback)
                if ev:
                    self._agent_sent_events.append(ev)

    def _handle_approval_command(self, body: str, approval_room_id: str, client: MatrixHttpClient) -> None:
        text = body.strip()
        if not text.startswith("!"):
            return
        parts = text.split(maxsplit=2)
        cmd = parts[0].lower()

        reply = ""
        if cmd == "!ok" and len(parts) >= 2:
            _, reply = self.approve_draft(parts[1])
        elif cmd == "!edit" and len(parts) >= 3:
            _, reply = self.approve_draft(parts[1], edited_text=parts[2])
        elif cmd == "!no" and len(parts) >= 2:
            _, reply = self.reject_draft(parts[1])
        elif cmd == "!list":
            pending = self.storage.list_drafts(status="pending", limit=20)
            if not pending:
                reply = "📭 当前没有待审批草稿。"
            else:
                lines = [f"📋 待审批草稿 ({len(pending)} 条)："]
                for d in pending:
                    lines.append(f"• #{d['draft_id']} | {d['sender']} | 拟复：{d['draft_text'][:60]}")
                reply = "\n".join(lines)
        elif cmd == "!status":
            st = self.get_status()
            reply = (
                f"🤖 Matrix Agent Hub 状态\n"
                f"• 账号：{st['user_id'] or '未登录'}\n"
                f"• 默认策略：{st['default_level']}\n"
                f"• 当前 CLI：{st['active_adapter']}\n"
                f"• 待审批草稿：{st['pending_drafts_count']} 条\n"
                f"• E2EE 扩展：{'已安装' if st['e2e_library_installed'] else '未安装（明文模式）'}"
            )
        else:
            reply = "可用指令：!ok <ID> | !edit <ID> <新内容> | !no <ID> | !list | !status"

        if reply:
            ev = client.send_text(approval_room_id, reply)
            if ev:
                self._agent_sent_events.append(ev)
