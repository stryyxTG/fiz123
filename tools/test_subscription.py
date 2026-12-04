from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from shopbot.subscription import chat_member_is_active, required_channel_prompt_text


class RequiredSubscriptionTests(unittest.TestCase):
    def test_active_members_are_accepted(self) -> None:
        for status in ("creator", "owner", "administrator", "member"):
            self.assertTrue(chat_member_is_active(SimpleNamespace(status=status)))
        self.assertTrue(chat_member_is_active(SimpleNamespace(status="restricted", is_member=True)))

    def test_left_or_banned_users_are_rejected(self) -> None:
        for status in ("left", "kicked", "banned", "restricted", ""):
            self.assertFalse(chat_member_is_active(SimpleNamespace(status=status, is_member=False)))

    def test_prompt_has_subscription_instruction(self) -> None:
        text = required_channel_prompt_text()
        self.assertIn("Подписка обязательна", text)
        self.assertIn("Проверить", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)