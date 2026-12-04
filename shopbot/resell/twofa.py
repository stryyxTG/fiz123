from __future__ import annotations

from telethon.client.auth import pwd_mod
from telethon.tl.functions.account import GetPasswordRequest
from telethon.tl.functions.auth import CheckPasswordRequest

from .pacing import TelegramActionPacer


async def update_account_2fa(
    client,
    target_password: str,
    current_password: str = "",
    *,
    pacer: TelegramActionPacer | None = None,
) -> bool:
    """Set the account cloud password and verify the exact password with Telegram."""
    target_password = (target_password or "").strip()
    if not target_password:
        return False

    current_password = (current_password or "").strip()
    if pacer:
        await pacer.wait_turn("2fa_update")
    if current_password:
        await client.edit_2fa(current_password=current_password, new_password=target_password)
    else:
        await client.edit_2fa(new_password=target_password)

    if pacer:
        await pacer.wait_turn("2fa_verify")
    password_state = await client(GetPasswordRequest())
    if not getattr(password_state, "has_password", False):
        raise RuntimeError("2FA was not enabled after Telegram password update")
    await client(CheckPasswordRequest(pwd_mod.compute_check(password_state, target_password)))
    return True



async def apply_resell_config_2fa(
    client,
    flow,
    target_password: str,
    current_password: str = "",
    *,
    pacer: TelegramActionPacer | None = None,
) -> bool:
    """Apply configured resale 2FA and verify Telegram accepted it."""
    changed = await update_account_2fa(
        client,
        target_password,
        current_password,
        pacer=pacer,
    )
    if not changed:
        return False

    target_password = target_password.strip()
    flow.password_used = target_password
    flow.metadata = dict(flow.metadata or {})
    flow.metadata["twofa_password"] = target_password
    flow.metadata["twoFA"] = target_password
    return True


async def remove_account_2fa(
    client,
    current_password: str = "",
    *,
    pacer: TelegramActionPacer | None = None,
) -> bool:
    """Remove cloud 2FA when it is enabled and verify the account is left without it."""
    if pacer:
        await pacer.wait_turn("2fa_state")
    password_state = await client(GetPasswordRequest())
    if not getattr(password_state, "has_password", False):
        return False

    current_password = (current_password or "").strip()
    if not current_password:
        raise RuntimeError("На аккаунте включена 2FA, но пароль не указан в JSON")

    if pacer:
        await pacer.wait_turn("2fa_remove")
    await client.edit_2fa(current_password=current_password, new_password=None)

    if pacer:
        await pacer.wait_turn("2fa_removed_verify")
    password_state = await client(GetPasswordRequest())
    if getattr(password_state, "has_password", False):
        raise RuntimeError("2FA не была снята после переавторизации")
    return True
