from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from aiogram.methods import SendMessage

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import shopbot.app as app


class FakeBot:
    def __init__(self, channel_error_factory=None):
        self.channel_error_factory = channel_error_factory
        self.calls: list[int] = []
        self.messages: list[str] = []
        self.channel_attempted = False

    async def send_message(self, chat_id, text, reply_markup=None):
        self.calls.append(int(chat_id))
        self.messages.append(str(text))
        if int(chat_id) == -100123 and not self.channel_attempted:
            self.channel_attempted = True
            if self.channel_error_factory:
                method = SendMessage(chat_id=chat_id, text=text, reply_markup=reply_markup)
                raise self.channel_error_factory(method)
        return SimpleNamespace(message_id=1)


async def run_case(factory, expected_delivered: int, expected_calls: list[int]) -> None:
    fake = FakeBot(factory)
    app.bot = fake
    delivered = await app.send_log_message("event", context="test")
    assert delivered == expected_delivered
    assert fake.calls == expected_calls


async def main() -> None:
    original_bot = app.bot
    original_settings = app.settings
    original_channel = app.LOG_CHANNEL_ID
    app.settings = SimpleNamespace(admin_ids={11, 22}, currency="$")
    app.LOG_CHANNEL_ID = -100123
    try:
        await run_case(None, 1, [-100123])
        await run_case(
            lambda method: TelegramNetworkError(method=method, message="response lost"),
            0,
            [-100123],
        )
        await run_case(
            lambda method: TelegramServerError(method=method, message="server error"),
            0,
            [-100123],
        )
        await run_case(
            lambda method: TelegramRetryAfter(method=method, message="rate limited", retry_after=1),
            0,
            [-100123],
        )
        await run_case(
            lambda method: TelegramBadRequest(method=method, message="chat not found"),
            2,
            [-100123, 11, 22],
        )

        audit_bot = FakeBot()
        app.bot = audit_bot
        await app.log_admin_action(11, "changed setting")
        assert audit_bot.calls == [-100123]
        assert "ADMIN" not in audit_bot.messages[0]
        assert "changed setting" in audit_bot.messages[0]

        original_get_user = app.get_user

        async def fake_get_user(user_id: int):
            return {
                "user_id": user_id,
                "username": "newbie",
                "first_name": "New",
                "balance": 0.0,
            }

        app.get_user = fake_get_user
        try:
            audit_bot = FakeBot()
            app.bot = audit_bot
            await app.log_purchase(
                "new_user",
                user_id=33,
                username="newbie",
                first_name="New",
                last_name="User",
                language_code="en",
                is_premium=False,
            )
            assert audit_bot.calls == [-100123]
            assert "newbie" in audit_bot.messages[0]
        finally:
            app.get_user = original_get_user
    finally:
        app.bot = original_bot
        app.settings = original_settings
        app.LOG_CHANNEL_ID = original_channel

    original_get_user = app.get_user
    original_upsert_user = app.upsert_user
    original_log_purchase = app.log_purchase
    original_ensure_known_user_profile = app.ensure_known_user_profile
    stored: dict[int, dict] = {}
    events: list[tuple[str, dict]] = []

    async def registration_get_user(user_id: int):
        return stored.get(user_id)

    async def registration_upsert_user(user_id: int, username, first_name):
        stored[user_id] = {"user_id": user_id, "username": username, "first_name": first_name}

    async def registration_log_purchase(event_type: str, **data):
        events.append((event_type, data))

    app.get_user = registration_get_user
    app.upsert_user = registration_upsert_user
    app.log_purchase = registration_log_purchase
    try:
        user = SimpleNamespace(
            id=44,
            username="first_seen",
            first_name="First",
            last_name="Seen",
            language_code="en",
            is_premium=False,
        )
        assert await app.ensure_known_user_profile(user) is True
        assert await app.ensure_known_user_profile(user) is False
        assert len(events) == 1
        assert events[0][0] == "new_user"
        assert events[0][1]["user_id"] == 44

        order: list[str] = []

        async def registration_probe(_user):
            order.append("registered")
            return False

        async def handler(_event, _data):
            order.append("handled")

        app.ensure_known_user_profile = registration_probe
        await app.UserRegistrationMiddleware()(handler, object(), {"event_from_user": user})
        assert order == ["registered", "handled"]
    finally:
        app.get_user = original_get_user
        app.upsert_user = original_upsert_user
        app.log_purchase = original_log_purchase
        app.ensure_known_user_profile = original_ensure_known_user_profile

    print("log delivery and registration policy: OK")


if __name__ == "__main__":
    asyncio.run(main())