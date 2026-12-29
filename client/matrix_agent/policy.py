"""Deterministic 4-level autonomy policy engine (L0/L1/L2/L3) with cooldown downgrade."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

VALID_LEVELS = {"L0", "L1", "L2", "L3"}


@dataclass
class PolicyDecision:
    level: str
    adapter: str
    system_prompt: str
    reason: str
    rule_name: str = ""
    downgraded_from_l3: bool = False
    matched_keyword: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "level": self.level,
            "adapter": self.adapter,
            "system_prompt": self.system_prompt,
            "reason": self.reason,
            "rule_name": self.rule_name,
            "downgraded_from_l3": self.downgraded_from_l3,
            "matched_keyword": self.matched_keyword,
        }


class PolicyEngine:
    """Evaluates incoming messages outside the LLM for deterministic safety."""

    def __init__(self) -> None:
        # room_id -> last L3 auto-reply timestamp
        self._last_auto_reply: dict[str, float] = {}

    def record_auto_reply(self, room_id: str, now: float | None = None) -> None:
        self._last_auto_reply[room_id] = now if now is not None else time.time()

    def evaluate(
        self,
        config: dict[str, Any],
        sender: str,
        room_id: str,
        text: str,
        *,
        dry_run: bool = False,
        now: float | None = None,
    ) -> PolicyDecision:
        policy = config.get("policy", {})
        cli_cfg = config.get("cli", {})
        default_adapter = str(cli_cfg.get("active_adapter", "echo"))
        default_prompt = str(cli_cfg.get("system_prompt", ""))
        default_level = str(policy.get("default_level", "L2")).upper()
        if default_level not in VALID_LEVELS:
            default_level = "L2"

        # 1. Hard security override: urgent keywords ALWAYS escalate to L1 (never call CLI)
        urgent_keywords = policy.get("urgent_keywords_escalate_to_L1", []) or []
        lower_text = text.lower()
        for kw in urgent_keywords:
            kw_str = str(kw).strip()
            if kw_str and kw_str.lower() in lower_text:
                return PolicyDecision(
                    level="L1",
                    adapter="",
                    system_prompt="",
                    reason=f"命中高危敏感词「{kw_str}」，强制降级为 L1 人工接管",
                    rule_name="urgent_keyword_guard",
                    matched_keyword=kw_str,
                )

        # 2. Ordered multi-rule routing (rules[])
        level = ""
        adapter = default_adapter
        system_prompt = default_prompt
        reason = ""
        rule_name = ""

        for idx, rule in enumerate(policy.get("rules", []) or []):
            if not isinstance(rule, dict) or not rule.get("enabled", True):
                continue
            m_sender = str(rule.get("match_sender", "")).strip()
            m_room = str(rule.get("match_room_id", "")).strip()
            m_regex = str(rule.get("match_regex", "")).strip()
            if not (m_sender or m_room or m_regex):
                continue

            if m_sender and m_sender != sender:
                continue
            if m_room and m_room != room_id:
                continue
            if m_regex:
                try:
                    if not re.search(m_regex, text, re.IGNORECASE):
                        continue
                except re.error:
                    continue

            r_level = str(rule.get("level", default_level)).upper()
            level = r_level if r_level in VALID_LEVELS else default_level
            if str(rule.get("adapter", "")).strip():
                adapter = str(rule["adapter"]).strip()
            if str(rule.get("system_prompt", "")).strip():
                system_prompt = str(rule["system_prompt"]).strip()
            rule_name = str(rule.get("name") or rule.get("id") or f"rule-{idx + 1}")
            reason = f"命中规则「{rule_name}」"
            break

        # 3. Legacy sender_overrides fallback
        if not level:
            overrides = policy.get("sender_overrides", {}) or {}
            if sender in overrides:
                ov_level = str(overrides[sender]).upper()
                level = ov_level if ov_level in VALID_LEVELS else default_level
                rule_name = f"sender_override:{sender}"
                reason = f"命中联系人覆盖策略 ({sender} -> {level})"

        # 4. Default level fallback
        if not level:
            level = default_level
            rule_name = "default"
            reason = f"使用默认策略 ({level})"

        # 5. L3 cooldown guard -> downgrade to L2 to prevent spam / Denial of Wallet
        downgraded = False
        if level == "L3" and not dry_run:
            cooldown = float(policy.get("auto_reply_cooldown_seconds", 30) or 0)
            if cooldown > 0:
                ts = now if now is not None else time.time()
                last = self._last_auto_reply.get(room_id, 0.0)
                if last > 0 and (ts - last) < cooldown:
                    remaining = max(1, int(cooldown - (ts - last)))
                    level = "L2"
                    downgraded = True
                    reason = f"{reason}；处于 L3 冷却期（剩余 {remaining}s），自动降级为 L2 审批"

        return PolicyDecision(
            level=level,
            adapter=adapter if level in ("L2", "L3") else "",
            system_prompt=system_prompt,
            reason=reason,
            rule_name=rule_name,
            downgraded_from_l3=downgraded,
        )
