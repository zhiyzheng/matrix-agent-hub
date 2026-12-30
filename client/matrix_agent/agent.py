"""Core P2P Agent runtime: direct/ephemeral E2EE messaging, debounce, human takeover, 4-level policy, and CLI dispatch."""

from __future__ import annotations

import base64
import collections
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from .cli_adapters import build_prompt_payload, invoke_adapter
from .config import ConfigManager
from .p2p_transport import P2PTransport
from .policy import PolicyEngine
from .storage import Storage


@dataclass
class _DebounceBatch:
    peer_id: str
    messages: list[str] = field(default_factory=list)
    timer: threading.Timer | None = None


class P2PAgent:
    """Zero-cloud-storage P2P Agent engine with local SQLite drafts/history and hot-reloaded config."""

    def __init__(self, config_manager: ConfigManager, storage: Storage) -> None:
        self.config_manager = config_manager
        self.storage = storage
        self.policy = PolicyEngine()

        self.transport = P2PTransport(
            on_message=self._on_incoming_p2p_message,
            on_attachment=self._on_incoming_p2p_attachment,
            on_log=lambda lvl, msg: self.log(lvl, msg),
        )

        self._debounce_lock = threading.RLock()
        self._batches: dict[str, _DebounceBatch] = {}

        self._logs_lock = threading.RLock()
        self._logs: collections.deque[dict[str, Any]] = collections.deque(maxlen=300)
        self._running = False

    # ---- Logging & Status ----
    def log(self, level: str, message: str, *, peer_id: str = "") -> None:
        entry = {
            "ts": time.time(),
            "level": level.upper(),
            "message": message,
            "peer_id": peer_id,
        }
        with self._logs_lock:
            self._logs.append(entry)

    def get_logs(self, limit: int = 120) -> list[dict[str, Any]]:
        with self._logs_lock:
            items = list(self._logs)
        return items[-limit:]

    def get_status(self) -> dict[str, Any]:
        cfg = self.config_manager.get()
        p2p = cfg.get("p2p", {})
        pending = self.storage.list_drafts(status="pending", limit=200)
        online_peers = self.transport.get_online_peers()
        return {
            "mode": "p2p-zero-storage",
            "running": self._running,
            "connected": self.transport.connected,
            "peer_id": p2p.get("peer_id", ""),
            "user_code": p2p.get("user_code", ""),
            "display_name": p2p.get("display_name", ""),
            "signaling_url": p2p.get("signaling_url", ""),
            "direct_url": self.transport.direct_url,
            "online_peers_count": len(online_peers),
            "online_peers": online_peers,
            "active_adapter": cfg.get("cli", {}).get("active_adapter", ""),
            "default_level": cfg.get("policy", {}).get("default_level", "L2"),
            "pending_drafts_count": len(pending),
            "last_error": self.transport.last_error,
        }

    # ---- Lifecycle ----
    def start(self) -> None:
        if self._running:
            return
        self._running = True
        cfg = self.config_manager.get()
        self.transport.start(cfg.get("p2p", {}))
        self.log("INFO", "AgentLink P2P 端侧引擎已启动（纯端到端模式，云端零消息存储）")

    def stop(self) -> None:
        self._running = False
        with self._debounce_lock:
            for batch in self._batches.values():
                if batch.timer:
                    batch.timer.cancel()
            self._batches.clear()
        self.transport.stop()
        self.log("INFO", "AgentLink P2P 引擎已停止")

    def reload_p2p_config(self) -> None:
        cfg = self.config_manager.get()
        self.transport.reconnect(cfg.get("p2p", {}))

    # ---- Outgoing User Message (triggers Human Takeover cancellation!) ----
    def send_user_message(self, target_peer_id: str, text: str) -> dict[str, Any]:
        target = target_peer_id.strip()
        body = text.strip()
        if not target or not body:
            return {"ok": False, "code": "INVALID", "error": "缺少目标节点或消息内容"}

        # Human replied manually -> cancel any pending AI debounce for this peer!
        self._cancel_debounce_for_human_takeover(target)

        res = self.transport.send_message(target, body)
        if res.get("ok"):
            me = self.transport.peer_id or "me"
            self.storage.record_message(target, res.get("msg_id") or uuid.uuid4().hex, me, body, is_self=True)
            self.log("INFO", f"已发送给 {target} (via {res.get('via')}): {body[:60]}", peer_id=target)
        else:
            self.log("WARN", f"发送给 {target} 失败 ({res.get('code')}): {res.get('error')}", peer_id=target)
        return res

    def send_user_attachment(
        self,
        target_peer_id: str,
        filename: str,
        mime: str,
        raw_bytes: bytes,
        caption: str = "",
    ) -> dict[str, Any]:
        target = target_peer_id.strip()
        if not target or not filename or not raw_bytes:
            return {"ok": False, "code": "INVALID", "error": "缺少目标节点或文件内容"}

        self._cancel_debounce_for_human_takeover(target)
        res = self.transport.send_attachment(target, filename, mime, raw_bytes, caption=caption)
        if res.get("ok"):
            msg_id = str(res.get("msg_id") or uuid.uuid4().hex[:10])
            stored = self.storage.save_attachment(msg_id, filename, raw_bytes)
            label = f"[图片: {filename}]" if mime.startswith("image/") else f"[文件: {filename}]"
            body = f"{label} {caption}".strip()
            me = self.transport.peer_id or "me"
            self.storage.record_message(
                target,
                msg_id,
                me,
                body,
                is_self=True,
                attachment_name=filename,
                attachment_mime=mime,
                attachment_size=len(raw_bytes),
                attachment_file=stored,
            )
            self.log("INFO", f"已发送附件给 {target} (via {res.get('via')}): {filename} ({len(raw_bytes)}B)", peer_id=target)
        else:
            self.log("WARN", f"发送附件给 {target} 失败：{res.get('error')}", peer_id=target)
        return res

    # ---- Incoming P2P Message & Attachment Handling ----
    def _on_incoming_p2p_attachment(self, sender_peer_id: str, plain: dict[str, Any], msg_id: str, via: str) -> None:
        cfg = self.config_manager.get()
        filename = str(plain.get("filename") or "file.bin")
        mime = str(plain.get("mime") or "application/octet-stream")
        caption = str(plain.get("text") or "").strip()
        data_b64 = str(plain.get("data_b64") or "")
        try:
            raw_bytes = base64.b64decode(data_b64)
        except Exception as exc:
            self.log("ERROR", f"来自 {sender_peer_id} 的附件解码失败：{exc}", peer_id=sender_peer_id)
            return

        stored = self.storage.save_attachment(msg_id, filename, raw_bytes)
        label = f"[图片: {filename}]" if mime.startswith("image/") else f"[文件: {filename}]"
        body = f"{label} {caption}".strip()
        self.storage.record_message(
            sender_peer_id,
            msg_id,
            sender_peer_id,
            body,
            is_self=False,
            attachment_name=filename,
            attachment_mime=mime,
            attachment_size=len(raw_bytes),
            attachment_file=stored,
        )
        self.log("INFO", f"收到来自 {sender_peer_id} 的加密附件 (via {via}): {filename} ({len(raw_bytes)}B)", peer_id=sender_peer_id)
        self._enqueue_incoming(sender_peer_id, body, cfg)
    def _on_incoming_p2p_message(self, sender_peer_id: str, text: str, msg_id: str, via: str) -> None:
        cfg = self.config_manager.get()
        self.storage.record_message(sender_peer_id, msg_id, sender_peer_id, text, is_self=False)
        self.log("INFO", f"收到来自 {sender_peer_id} 的加密消息 (via {via}): {text[:80]}", peer_id=sender_peer_id)
        self._enqueue_incoming(sender_peer_id, text, cfg)

    def _cancel_debounce_for_human_takeover(self, peer_id: str) -> None:
        with self._debounce_lock:
            batch = self._batches.pop(peer_id, None)
            if batch and batch.timer:
                batch.timer.cancel()
                self.log("INFO", f"检测到你已亲自回复 {peer_id}，已自动取消 AI 拟稿", peer_id=peer_id)
                self.storage.add_audit("human_takeover", "用户在防抖期内亲自回复，取消 AI 触发", room_id=peer_id, sender=peer_id)

    def _enqueue_incoming(self, sender_peer_id: str, text: str, cfg: dict[str, Any]) -> None:
        debounce_sec = float(cfg.get("policy", {}).get("debounce_seconds", 6) or 0)

        # Urgent keywords bypass debounce immediately
        quick_check = self.policy.evaluate(cfg, sender_peer_id, sender_peer_id, text, dry_run=True)
        if quick_check.matched_keyword or debounce_sec <= 0:
            self._process_aggregated_turn(sender_peer_id, text)
            return

        with self._debounce_lock:
            batch = self._batches.get(sender_peer_id)
            if batch:
                if batch.timer:
                    batch.timer.cancel()
                batch.messages.append(text)
            else:
                batch = _DebounceBatch(peer_id=sender_peer_id, messages=[text])
                self._batches[sender_peer_id] = batch

            timer = threading.Timer(debounce_sec, self._flush_debounce, args=(sender_peer_id,))
            timer.daemon = True
            batch.timer = timer
            timer.start()

    def _flush_debounce(self, peer_id: str) -> None:
        with self._debounce_lock:
            batch = self._batches.pop(peer_id, None)
        if not batch or not batch.messages:
            return
        combined = "\n".join(batch.messages)
        self._process_aggregated_turn(batch.peer_id, combined)

    # ---- Policy Evaluation & CLI Dispatch ----
    def _process_aggregated_turn(self, sender_peer_id: str, combined_text: str) -> None:
        cfg = self.config_manager.get()
        decision = self.policy.evaluate(cfg, sender_peer_id, sender_peer_id, combined_text, dry_run=False)
        self.log("INFO", f"[{decision.level}] {sender_peer_id} -> {decision.reason}", peer_id=sender_peer_id)

        if decision.level == "L0":
            self.storage.add_audit("L0_silent", decision.reason, room_id=sender_peer_id, sender=sender_peer_id, level="L0")
            return

        if decision.level == "L1":
            self.storage.add_audit("L1_escalate", decision.reason, room_id=sender_peer_id, sender=sender_peer_id, level="L1")
            return

        adapters = cfg.get("cli", {}).get("adapters", {}) or {}
        adapter_name = decision.adapter or str(cfg.get("cli", {}).get("active_adapter", "echo"))
        adapter_cfg = adapters.get(adapter_name)
        if not isinstance(adapter_cfg, dict):
            err = f"未找到 CLI 适配器「{adapter_name}」"
            self.log("ERROR", err, peer_id=sender_peer_id)
            self.storage.add_audit("cli_missing", err, room_id=sender_peer_id, sender=sender_peer_id, level=decision.level)
            return

        ctx_limit = int(cfg.get("policy", {}).get("context_messages", 10) or 10)
        context = self.storage.get_room_context(sender_peer_id, limit=ctx_limit)
        prompt = build_prompt_payload(decision.system_prompt, sender_peer_id, combined_text, context_messages=context)
        timeout_sec = int(cfg.get("cli", {}).get("timeout_seconds", 60) or 60)

        result = invoke_adapter(
            adapter_cfg,
            prompt,
            system_prompt=decision.system_prompt,
            timeout_seconds=timeout_sec,
        )
        if not result.get("ok"):
            err = f"CLI ({adapter_name}) 调用失败：{result.get('error', '未知错误')}"
            self.log("ERROR", err, peer_id=sender_peer_id)
            self.storage.add_audit("cli_error", err, room_id=sender_peer_id, sender=sender_peer_id, level=decision.level)
            return

        reply_text = str(result["output"]).strip()
        prefix = str(cfg.get("policy", {}).get("reply_prefix", ""))
        if prefix:
            reply_text = f"{prefix}{reply_text}"

        if decision.level == "L3":
            send_res = self.transport.send_message(sender_peer_id, reply_text)
            if send_res.get("ok"):
                self.policy.record_auto_reply(sender_peer_id)
                me = self.transport.peer_id or "me"
                self.storage.record_message(
                    sender_peer_id, send_res.get("msg_id") or uuid.uuid4().hex, me, reply_text, is_self=True
                )
                self.storage.add_audit(
                    "L3_auto_replied",
                    f"via={send_res.get('via')}, adapter={adapter_name}, elapsed={result['elapsed_ms']}ms",
                    room_id=sender_peer_id,
                    sender=sender_peer_id,
                    level="L3",
                )
                self.log("INFO", f"⚡ [L3 自动已复] -> {sender_peer_id} (via {send_res.get('via')})", peer_id=sender_peer_id)
            else:
                self.log("WARN", f"L3 自动回复未送达（对方已离线）：{send_res.get('error')}", peer_id=sender_peer_id)
            return

        # L2: Create pending draft in local SQLite
        draft = self.storage.create_draft(
            room_id=sender_peer_id,
            sender=sender_peer_id,
            incoming_text=combined_text,
            draft_text=reply_text,
            adapter_name=adapter_name,
            rule_name=decision.rule_name,
        )
        self.storage.add_audit(
            "L2_draft_created",
            f"draft_id={draft['draft_id']}, adapter={adapter_name}, reason={decision.reason}",
            room_id=sender_peer_id,
            sender=sender_peer_id,
            level="L2",
        )
        self.log("INFO", f"📝 [L2 草稿待审批 #{draft['draft_id']}] {sender_peer_id} -> {reply_text[:60]}", peer_id=sender_peer_id)

    # ---- Approval Actions ----
    def approve_draft(self, draft_id: str, edited_text: str | None = None) -> tuple[bool, str]:
        draft = self.storage.get_draft(draft_id)
        if not draft or draft["status"] != "pending":
            return False, f"未找到待审批草稿 #{draft_id}"

        final_text = edited_text.strip() if edited_text is not None and edited_text.strip() else draft["draft_text"]
        res = self.transport.send_message(draft["room_id"], final_text)
        if not res.get("ok"):
            return False, str(res.get("error", "对方当前离线，无法发送"))

        me = self.transport.peer_id or "me"
        self.storage.record_message(draft["room_id"], res.get("msg_id") or uuid.uuid4().hex, me, final_text, is_self=True)
        self.storage.resolve_draft(draft_id, "approved", final_text=final_text)
        self.storage.add_audit(
            "L2_approved",
            f"draft_id={draft_id}, via={res.get('via')}, text={final_text[:120]}",
            room_id=draft["room_id"],
            sender=draft["sender"],
            level="L2",
        )
        self.log("INFO", f"✅ 已批准发送草稿 #{draft_id} -> {draft['room_id']} (via {res.get('via')})", peer_id=draft["room_id"])
        return True, f"✅ 已通过 {res.get('via')} 发送给 {draft['sender']}：{final_text}"

    def reject_draft(self, draft_id: str) -> tuple[bool, str]:
        ok = self.storage.resolve_draft(draft_id, "rejected")
        if not ok:
            return False, f"未找到待审批草稿 #{draft_id}"
        self.storage.add_audit("L2_rejected", f"draft_id={draft_id}", level="L2")
        self.log("INFO", f"已忽略草稿 #{draft_id}")
        return True, f"🗑️ 已忽略草稿 #{draft_id}"
