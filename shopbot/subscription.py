from __future__ import annotations

from typing import Any


MEMBER_STATUSES = {"creator", "administrator", "member", "owner"}


def chat_member_is_active(member: Any) -> bool:
    """Return whether Telegram considers a ChatMember an active channel member."""
    status = str(getattr(member, "status", "") or "").casefold()
    if status in MEMBER_STATUSES:
        return True
    return status == "restricted" and bool(getattr(member, "is_member", False))


def required_channel_prompt_text() -> str:
    return (
        "<b>Подписка обязательна</b>\n\n"
        "Чтобы пользоваться ботом, подпишитесь на наш канал и нажмите «Проверить»."
    )