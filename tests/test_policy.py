"""Unit tests for the 4-level deterministic policy engine."""

from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "client"))

from matrix_agent.config import DEFAULT_CONFIG
from matrix_agent.policy import PolicyEngine


class TestPolicyEngine(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = PolicyEngine()
        self.cfg = copy.deepcopy(DEFAULT_CONFIG)
        self.cfg["policy"]["rules"] = [
            {
                "id": "r1",
                "name": "测试号自动回复",
                "enabled": True,
                "match_sender": "@bot-test:chat.example.com",
                "match_room_id": "",
                "match_regex": "",
                "level": "L3",
                "adapter": "echo",
                "system_prompt": "简洁回复",
            },
            {
                "id": "r2",
                "name": "大群静默",
                "enabled": True,
                "match_sender": "",
                "match_room_id": "!biggroup:chat.example.com",
                "match_regex": "",
                "level": "L0",
                "adapter": "",
                "system_prompt": "",
            },
            {
                "id": "r3",
                "name": "周报正则路由",
                "enabled": True,
                "match_sender": "",
                "match_room_id": "",
                "match_regex": r"周报|进度",
                "level": "L2",
                "adapter": "claude",
                "system_prompt": "按工作风格拟稿",
            },
        ]

    def test_urgent_keyword_overrides_everything_to_l1(self) -> None:
        # Even for an L3 sender, urgent keyword MUST escalate to L1 and clear adapter
        dec = self.engine.evaluate(
            self.cfg,
            sender="@bot-test:chat.example.com",
            room_id="!r1:chat.example.com",
            text="帮我发一下短信验证码",
        )
        self.assertEqual(dec.level, "L1")
        self.assertEqual(dec.adapter, "")
        self.assertEqual(dec.matched_keyword, "验证码")

    def test_rule_matching_sender_room_and_regex(self) -> None:
        d1 = self.engine.evaluate(self.cfg, "@bot-test:chat.example.com", "!r1:x", "你好")
        self.assertEqual(d1.level, "L3")
        self.assertEqual(d1.adapter, "echo")
        self.assertEqual(d1.system_prompt, "简洁回复")

        d2 = self.engine.evaluate(self.cfg, "@anyone:x", "!biggroup:chat.example.com", "闲聊")
        self.assertEqual(d2.level, "L0")
        self.assertEqual(d2.adapter, "")

        d3 = self.engine.evaluate(self.cfg, "@colleague:x", "!dm:x", "本周周报发了吗")
        self.assertEqual(d3.level, "L2")
        self.assertEqual(d3.adapter, "claude")
        self.assertEqual(d3.system_prompt, "按工作风格拟稿")

    def test_l3_cooldown_downgrades_to_l2(self) -> None:
        self.cfg["policy"]["auto_reply_cooldown_seconds"] = 30
        d_first = self.engine.evaluate(self.cfg, "@bot-test:chat.example.com", "!r1:x", "hi", now=1000.0)
        self.assertEqual(d_first.level, "L3")
        self.assertFalse(d_first.downgraded_from_l3)

        self.engine.record_auto_reply("!r1:x", now=1000.0)

        # Within 30s cooldown -> must downgrade to L2
        d_second = self.engine.evaluate(self.cfg, "@bot-test:chat.example.com", "!r1:x", "hi again", now=1010.0)
        self.assertEqual(d_second.level, "L2")
        self.assertTrue(d_second.downgraded_from_l3)

        # After 30s cooldown -> back to L3
        d_third = self.engine.evaluate(self.cfg, "@bot-test:chat.example.com", "!r1:x", "hi later", now=1035.0)
        self.assertEqual(d_third.level, "L3")
        self.assertFalse(d_third.downgraded_from_l3)

    def test_default_fallback_is_l2(self) -> None:
        dec = self.engine.evaluate(self.cfg, "@stranger:x", "!dm2:x", "周末有空吗")
        self.assertEqual(dec.level, "L2")
        self.assertEqual(dec.rule_name, "default")


if __name__ == "__main__":
    unittest.main()
