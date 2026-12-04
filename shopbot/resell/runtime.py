from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from typing import Any, Callable

from aiogram.exceptions import TelegramBadRequest
from telethon.tl.functions.account import GetAuthorizationsRequest


_seller_process_locks: dict[int, asyncio.Lock] = {}


def get_seller_process_lock(seller_id: int) -> asyncio.Lock:
    """Return the per-seller lock used to serialize resell uploads."""
    lock = _seller_process_locks.get(seller_id)
    if lock is None:
        lock = asyncio.Lock()
        _seller_process_locks[seller_id] = lock
    return lock


def process_busy_text() -> str:
    return (
        "⏳ У вас уже идёт обработка залива.\n\n"
        "Дождитесь завершения текущего процесса, потом запустите следующий."
    )


async def wait_for_single_authorization(
    progress: Any,
    flow: Any,
    *,
    timeout_seconds: int = 900,
    interval_seconds: int = 7,
    pacer: Any | None = None,
    cancel_keyboard_factory: Callable[[], Any] | None = None,
) -> None:
    """Wait until the seller leaves only the newly created session active."""
    deadline = time.monotonic() + timeout_seconds
    last_status_text = ""
    while True:
        if pacer:
            await pacer.wait_turn("code_authorizations_poll")
        result = await flow.client(GetAuthorizationsRequest())
        authorizations = list(getattr(result, "authorizations", []) or [])
        total = len(authorizations)
        current_count = sum(1 for authorization in authorizations if getattr(authorization, "current", False))
        if total == 1 and current_count == 1:
            return

        status_text = (
            "Аккаунт вошёл. Теперь выйдите с аккаунта на всех устройствах и удалите все посторонние устройства, "
            "оставив только текущую сессию бота.\n\n"
            f"Сейчас активных устройств: <b>{total}</b>.\n"
            "Бот сам продолжит, когда останется 1 устройство."
        )
        if status_text != last_status_text:
            with suppress(TelegramBadRequest):
                await progress.edit_text(
                    status_text,
                    reply_markup=cancel_keyboard_factory() if cancel_keyboard_factory else None,
                )
            last_status_text = status_text

        if time.monotonic() >= deadline:
            raise RuntimeError("Ожидание очистки устройств истекло. Нужно оставить только текущую сессию бота.")
        await asyncio.sleep(interval_seconds)