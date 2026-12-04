import asyncio
import contextvars
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import time
import unicodedata
import zipfile
from contextlib import suppress
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

import telethon
from telethon import TelegramClient, events
from telethon.tl import alltlobjects
from telethon.errors import AuthKeyNotFound, FreshResetAuthorisationForbiddenError, FloodWaitError, RPCError, SessionPasswordNeededError
from telethon.tl.functions import DestroyAuthKeyRequest
from telethon.tl.functions.account import GetAuthorizationsRequest
from telethon.tl.functions.auth import ResetAuthorizationsRequest
from telethon.tl.functions.channels import CreateChannelRequest, DeleteChannelRequest
from telethon.tl.functions.contacts import GetBlockedRequest, GetContactIDsRequest

from shopbot.session_metadata import ensure_telethon_compatible_session_file, random_desktop_profile
from shopbot.paths import DATA_DIR
from .pacing import TelegramActionPacer
from .twofa import remove_account_2fa, update_account_2fa
from .phone import require_russian_resell_phone

CODE_SENDER_ID = 777000
MAX_MEMBER_SIZE = 10 * 1024 * 1024
MAX_ARCHIVE_SIZE = 20 * 1024 * 1024
MAX_BATCH_ACCOUNTS = 100
MAX_BATCH_PARALLEL = 6
BATCH_START_STAGGER_SECONDS = 0.12
MAX_BATCH_START_STAGGER_SECONDS = 1.2
CODE_LOGIN_MAX_ATTEMPTS = 3
CODE_LOGIN_ATTEMPT_TIMEOUT_SECONDS = 60
TRANSIENT_OPERATION_MAX_ATTEMPTS = 6
TRANSIENT_RETRY_BASE_DELAY_SECONDS = 0.8
SOURCE_OPEN_ATTEMPTS_PER_PROXY = 4
SOURCE_OPEN_RETRY_BASE_DELAY_SECONDS = 0.35
SOURCE_OPEN_RETRY_MAX_DELAY_SECONDS = 1.2
REFRESH_ACCOUNT_TIMEOUT_SECONDS = 180
PRIVATE_CHECK_TIMEOUT_SECONDS = 15
LEOMATCHBOT_RPC_TIMEOUT_SECONDS = 10
LOGIN_RPC_TIMEOUT_SECONDS = 15


logger = logging.getLogger("shopbot.resell.refresher")


class RefreshBatchRiskGuard:
    """Add adaptive cooldown only after Telegram starts returning risk signals."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._cooldown_until = 0.0
        self._risk_events = 0

    async def wait_if_needed(self, label: object) -> None:
        async with self._lock:
            remaining = self._cooldown_until - time.monotonic()
        if remaining > 0:
            logger.info(
                "Refresh batch risk cooldown active | label=%s | wait_ms=%s",
                label,
                int(remaining * 1000),
            )
            await asyncio.sleep(remaining)

    async def record_failure(self, exc: Exception, label: object, friendly_error: str = "") -> None:
        raw = f"{exc.__class__.__name__} {exc} {friendly_error}".casefold()
        cooldown = 0.0
        reason = ""
        if "floodwait" in raw or "flood wait" in raw or "telegram ограничил" in raw:
            seconds = float(getattr(exc, "seconds", 0) or 0)
            cooldown = min(max(seconds, 5.0), 45.0)
            reason = "flood_wait"
        elif "frozenmethodinvalid" in raw or "frozen" in raw or "заморожен" in raw:
            self._risk_events += 1
            cooldown = min(2.0 + self._risk_events * 1.5, 8.0)
            reason = "frozen_method"

        if cooldown <= 0:
            return
        async with self._lock:
            self._cooldown_until = max(self._cooldown_until, time.monotonic() + cooldown)
        logger.info(
            "Refresh batch risk cooldown scheduled | label=%s | reason=%s | cooldown_ms=%s | risk_events=%s",
            label,
            reason,
            int(cooldown * 1000),
            self._risk_events,
        )


class TwoFactorDataMissingError(RuntimeError):
    """The source account requires 2FA but the paired JSON has no password."""

    status = "needs_2fa"


class AccountRequirementError(RuntimeError):
    """An account failed a private department requirement check."""

    status = "requirements_failed"

    def __init__(self, reason_code: str, internal_message: str) -> None:
        super().__init__(internal_message)
        self.reason_code = reason_code

ALLOWED_SOURCE_API_IDS = frozenset({4, 8, 2040})
SOURCE_API_ID_KEYS = ("api_id", "app_id", "apiId", "appId")
SOURCE_JSON_CONTAINERS = ("app", "client", "telegram", "telethon", "authorization", "account")


class UnsupportedSourceApiIdError(ValueError):
    status = "unsupported_api_id"
    reason_code = "unsupported_source_api_id"

    def __init__(self, raw_api_id: object) -> None:
        api_text = str(raw_api_id).strip() if raw_api_id not in (None, "") else "не указан"
        super().__init__(
            "Файлами принимаются только аккаунты с api_id 4, 8 или 2040. "
            f"Текущий api_id: {api_text}. Загрузите аккаунт методом «По коду»."
        )


def flattened_source_json(data: dict) -> dict:
    merged: dict = {}
    for key in SOURCE_JSON_CONTAINERS:
        value = data.get(key)
        if isinstance(value, dict):
            merged.update(value)
    merged.update(data)
    return merged


def require_supported_source_api_id(data: dict) -> int:
    sources = [
        value for key in SOURCE_JSON_CONTAINERS
        if isinstance((value := data.get(key)), dict)
    ]
    sources.append(data)
    raw_values = [
        source[key]
        for source in sources
        for key in SOURCE_API_ID_KEYS
        if source.get(key) not in (None, "")
    ]
    if not raw_values:
        raise UnsupportedSourceApiIdError(None)

    parsed_ids: set[int] = set()
    for raw_api_id in raw_values:
        if isinstance(raw_api_id, bool):
            raise UnsupportedSourceApiIdError(raw_api_id)
        api_text = str(raw_api_id).strip()
        if not api_text.isdecimal():
            raise UnsupportedSourceApiIdError(raw_api_id)
        parsed_ids.add(int(api_text))

    if len(parsed_ids) != 1:
        raise UnsupportedSourceApiIdError(", ".join(str(api_id) for api_id in sorted(parsed_ids)))
    api_id = next(iter(parsed_ids))
    if api_id not in ALLOWED_SOURCE_API_IDS:
        raise UnsupportedSourceApiIdError(api_id)
    return api_id

SPAMBOT_USERNAME = "SpamBot"
SPAMBOT_TIMEOUT_SECONDS = 20
LEOMATCHBOT_USERNAME = "leomatchbot"
LEOMATCHBOT_TIMEOUT_SECONDS = 20
LEOMATCHBOT_FIRST_START_PHRASES = (
    "выбери язык",
    "choose language",
    "выберите язык",
    "select language",
    "choose your language",
    "choose a language",
    "select your language",
    "select a language",
    "language selection",
    "what language do you speak",
)
LEOMATCHBOT_USED_ACCOUNT_PHRASES = (
    "так выглядит твоя анкета",
    "посмотреть анкеты",
    "заполнить анкету заново",
    "изменить фото/видео",
    "изменить текст анкеты",
    "this is what your profile looks like",
    "view profiles",
    "fill out the questionnaire again",
    "fill in the questionnaire again",
    "edit profile",
    "edit your profile",
)
CLEAN_ACCOUNT_PHRASES = (
    "good news",
    "no limits are currently applied",
    "no limits are applied",
    "no limits currently applied",
    "currently no limits",
    "currently no restrictions",
    "no restrictions are currently applied",
    "no restrictions currently applied",
    "no limitations are currently applied",
    "no limitations currently applied",
    "currently applied to your account",
    "you are free as a bird",
    "you're free as a bird",
    "youre free as a bird",
    "your account is free of any limits",
    "your account is free from any limits",
    "your account is free of any limitations",
    "your account is free from any limitations",
    "your account is free of any restrictions",
    "your account is free from any restrictions",
    "account is not limited",
    "your account is not limited",
    "no limits on your account",
    "no restrictions on your account",
    "\u043d\u0430 \u0432\u0430\u0448 \u0430\u043a\u043a\u0430\u0443\u043d\u0442 \u043d\u0435 \u043d\u0430\u043b\u043e\u0436\u0435\u043d\u043e \u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\u0438\u0439",
    "\u043d\u0430 \u0432\u0430\u0448 \u0430\u043a\u043a\u0430\u0443\u043d\u0442 \u043d\u0435 \u043d\u0430\u043b\u043e\u0436\u0435\u043d\u043e \u043d\u0438\u043a\u0430\u043a\u0438\u0445 \u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\u0438\u0439",
    "\u0432\u0430\u0448 \u0430\u043a\u043a\u0430\u0443\u043d\u0442 \u0441\u0432\u043e\u0431\u043e\u0434\u0435\u043d \u043e\u0442 \u043a\u0430\u043a\u0438\u0445 \u043b\u0438\u0431\u043e \u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\u0438\u0439",
    "\u0432\u0430\u0448 \u0430\u043a\u043a\u0430\u0443\u043d\u0442 \u0441\u0432\u043e\u0431\u043e\u0434\u0435\u043d \u043e\u0442 \u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\u0438\u0439",
    "\u0430\u043a\u043a\u0430\u0443\u043d\u0442 \u0441\u0432\u043e\u0431\u043e\u0434\u0435\u043d \u043e\u0442 \u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\u0438\u0439",
    "\u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\u0438\u0439 \u043d\u0435\u0442",
    "\u043d\u0435\u0442 \u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\u0438\u0439",
)
SPAMBOT_CLEAN_REGEXES = (
    re.compile(r"\bno\s+(?:account\s+)?(?:limits?|limitations?|restrictions?)\b"),
    re.compile(r"\b(?:limits?|limitations?|restrictions?)\s+(?:are\s+)?(?:not\s+)?(?:currently\s+)?applied\b"),
    re.compile(r"\baccount\s+is\s+(?:not\s+limited|free\s+(?:of|from))\b"),
    re.compile(r"\bfree\s+as\s+a\s+bird\b"),
    re.compile(r"\u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\w*\s+\u043d\u0435\u0442"),
    re.compile(r"\u043d\u0435\u0442\s+\u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\w*"),
    re.compile(r"\u043d\u0435\s+\u043d\u0430\u043b\u043e\u0436\u0435\u043d\w*\s+.*\u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d"),
    re.compile(r"\u0441\u0432\u043e\u0431\u043e\u0434\u0435\u043d\w*\s+\u043e\u0442\s+.*\u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d"),
)
LIMITED_ACCOUNT_PHRASES = (
    "limited",
    "restriction",
    "spam",
    "frozen",
    "ограничен",
    "ограничения",
    "спам",
    "заморожен",
)

def _preview_bot_response(text: str, limit: int = 220) -> str:
    preview = " ".join((text or "").split())
    if len(preview) > limit:
        preview = preview[:limit] + "..."
    return preview or "-"


def _extract_login_code(text: object) -> str | None:
    raw_text = str(text or "")
    match = re.search(r"(?<!\d)(\d(?:[\d\s\-\u2010-\u2015\u2212\u200b\u200c\u200d]{3,18}\d)?)(?!\d)", raw_text)
    if not match:
        return None
    digits: list[str] = []
    for char in match.group(1):
        try:
            digits.append(str(unicodedata.decimal(char)))
        except (TypeError, ValueError):
            pass
    code = "".join(digits)
    return code if 5 <= len(code) <= 8 else None

def _normalize_bot_response(text: str) -> str:
    normalized = (text or "").casefold().replace("?", "?").replace("?", "'").replace("`", "'")
    normalized = re.sub(r"[^0-9a-z\u0430-\u044f]+", " ", normalized)
    return " ".join(normalized.split())


def _is_spambot_clean_response(response_text: str) -> bool:
    if any(phrase in response_text for phrase in CLEAN_ACCOUNT_PHRASES):
        return True
    return any(pattern.search(response_text) for pattern in SPAMBOT_CLEAN_REGEXES)


async def check_spam_block(client: TelegramClient, *, pacer: TelegramActionPacer | None = None, channel_title: str | None = None) -> bool:
    """Check SpamBlock by trying to create and immediately delete a private channel."""
    created_channel = None
    title = " ".join(str(channel_title or "").split()).strip()
    if not title:
        try:
            me = await client.get_me()
            title = str(getattr(me, "phone", None) or getattr(me, "id", None) or "account")
        except Exception:
            title = "account"
    title = title[:120] or "account"

    try:
        if pacer:
            await pacer.wait_turn("spam_channel_create_check")
        logger.info("SpamBlock channel create check started | title=%s", title)
        result = await asyncio.wait_for(
            client(CreateChannelRequest(title=title, about="", megagroup=False, broadcast=True)),
            timeout=20,
        )
        chats = list(getattr(result, "chats", []) or [])
        created_channel = chats[0] if chats else None
        if created_channel is None:
            raise ValueError("Telegram did not return created channel")
        logger.info("SpamBlock channel create check passed | title=%s | channel_id=%s", title, getattr(created_channel, "id", None) or "-")
        return True
    except FloodWaitError as exc:
        logger.info("SpamBlock channel create check flood/restricted | title=%s | seconds=%s", title, exc.seconds)
        raise RuntimeError(f"SpamBlock/ограничение: Telegram не дал создать канал ({exc.__class__.__name__}, {exc.seconds} сек.)") from exc
    except asyncio.TimeoutError as exc:
        logger.info("SpamBlock channel create check timed out | title=%s", title)
        raise RuntimeError("SpamBlock/ограничение: Telegram не ответил на создание канала") from exc
    except RPCError as exc:
        logger.info("SpamBlock channel create check failed | title=%s | error=%s", title, exc.__class__.__name__)
        raise RuntimeError(f"SpamBlock/ограничение: Telegram не дал создать канал ({exc.__class__.__name__})") from exc
    except Exception as exc:
        logger.info("SpamBlock channel create check failed | title=%s | error=%s", title, exc.__class__.__name__)
        raise RuntimeError(f"SpamBlock/ограничение: не удалось подтвердить создание канала ({exc.__class__.__name__})") from exc
    finally:
        if created_channel is not None:
            try:
                if pacer:
                    await pacer.wait_turn("spam_channel_delete_cleanup")
                await asyncio.wait_for(client(DeleteChannelRequest(channel=created_channel)), timeout=20)
                logger.info("SpamBlock channel cleanup completed | title=%s | channel_id=%s", title, getattr(created_channel, "id", None) or "-")
            except Exception as exc:
                logger.warning("SpamBlock channel cleanup failed | title=%s | channel_id=%s | error=%s", title, getattr(created_channel, "id", None) or "-", exc.__class__.__name__)

async def check_leomatchbot_first_start(client: TelegramClient, *, pacer: TelegramActionPacer | None = None) -> bool:
    """Verify that @leomatchbot shows its initial language-selection prompt."""
    try:
        if pacer:
            await pacer.wait_turn("leomatchbot_check")
        sent = await asyncio.wait_for(client.send_message(LEOMATCHBOT_USERNAME, "/start"), timeout=LEOMATCHBOT_RPC_TIMEOUT_SECONDS)
        deadline = time.monotonic() + LEOMATCHBOT_TIMEOUT_SECONDS
        raw_response_text = ""

        while time.monotonic() < deadline:
            await asyncio.sleep(0.8)
            try:
                messages = await asyncio.wait_for(client.get_messages(LEOMATCHBOT_USERNAME, limit=8), timeout=LEOMATCHBOT_RPC_TIMEOUT_SECONDS)
            except RPCError:
                raise
            except Exception as exc:
                logger.info("DaVinci response poll failed | error=%s", exc.__class__.__name__)
                continue
            for message in messages:
                if getattr(message, "out", False):
                    continue
                message_id = int(getattr(message, "id", 0) or 0)
                sent_id = int(getattr(sent, "id", 0) or 0)
                if sent_id and message_id <= sent_id:
                    continue
                raw_response_text = getattr(message, "raw_text", "") or getattr(message, "message", "") or ""
                if raw_response_text:
                    break
            if raw_response_text:
                break

        if not raw_response_text:
            raise asyncio.TimeoutError()

        response_text = " ".join(raw_response_text.casefold().split())
        first_start_phrase = next((phrase for phrase in LEOMATCHBOT_FIRST_START_PHRASES if phrase in response_text), None)
        if first_start_phrase:
            logger.info("DaVinci first-start response accepted | marker=%r | preview=%s", first_start_phrase, _preview_bot_response(raw_response_text))
            return True
        used_account_phrase = next((phrase for phrase in LEOMATCHBOT_USED_ACCOUNT_PHRASES if phrase in response_text), None)
        if used_account_phrase:
            logger.info("DaVinci used-account response detected | marker=%r | preview=%s", used_account_phrase, _preview_bot_response(raw_response_text))
            raise RuntimeError("@leomatchbot показал существующую анкету: аккаунт уже использовался")
        logger.info("DaVinci unrecognized response | preview=%s", _preview_bot_response(raw_response_text))
        raise RuntimeError("@leomatchbot не показал стартовый экран выбора языка")
    except FloodWaitError as exc:
        raise RuntimeError(f"Telegram ограничил проверку @leomatchbot на {exc.seconds} сек.") from exc
    except asyncio.TimeoutError as exc:
        raise RuntimeError("@leomatchbot не ответил за отведённое время") from exc
    except RPCError as exc:
        raise RuntimeError(f"Не удалось проверить @leomatchbot: {exc.__class__.__name__}") from exc
    finally:
        try:
            await asyncio.wait_for(client.delete_dialog(LEOMATCHBOT_USERNAME), timeout=LEOMATCHBOT_RPC_TIMEOUT_SECONDS)
        except Exception as exc:
            logger.info("DaVinci dialog cleanup skipped | error=%s", exc.__class__.__name__)

async def check_blocklist_limit(client: TelegramClient, *, max_blocked: int = 4, pacer: TelegramActionPacer | None = None) -> int:
    """Reject accounts with more than ``max_blocked`` blocked users."""
    try:
        if pacer:
            await pacer.wait_turn("blocklist_check")
        result = await asyncio.wait_for(
            client(GetBlockedRequest(offset=0, limit=max_blocked + 1)),
            timeout=PRIVATE_CHECK_TIMEOUT_SECONDS,
        )
        blocked = list(getattr(result, "blocked", []) or [])
        count = len(blocked)
        logger.info("Refresh blocklist check loaded | count_at_least=%s | limit=%s", count, max_blocked)
        if count > max_blocked:
            raise AccountRequirementError("blocklist_limit", "В аккаунте 5+ человек в чёрном списке")
        return count
    except asyncio.TimeoutError as exc:
        raise RuntimeError("timeout: Telegram не ответил при проверке чёрного списка") from exc
    except RPCError as exc:
        if exc.__class__.__name__ == "FrozenMethodInvalidError":
            raise RuntimeError("\u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u0437\u0430\u043c\u043e\u0440\u043e\u0436\u0435\u043d Telegram, \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u0427\u0421 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430") from exc
        raise RuntimeError(f"\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c \u0447\u0451\u0440\u043d\u044b\u0439 \u0441\u043f\u0438\u0441\u043e\u043a: {exc.__class__.__name__}") from exc


async def check_contact_count_limit(client: TelegramClient, *, max_contacts: int = 5, pacer: TelegramActionPacer | None = None) -> int:
    """Reject accounts with more than ``max_contacts`` contacts using one read-only RPC."""
    try:
        if pacer:
            await pacer.wait_turn("contact_count_check")
        contact_ids = list(await asyncio.wait_for(
            client(GetContactIDsRequest(hash=0)),
            timeout=PRIVATE_CHECK_TIMEOUT_SECONDS,
        ) or [])
        count = len(contact_ids)
        logger.info("Refresh contact count check loaded | count=%s | limit=%s", count, max_contacts)
        if count > max_contacts:
            raise AccountRequirementError(
                "contact_count_limit",
                f"В аккаунте {count} контактов, допустимо не более {max_contacts}",
            )
        return count
    except AccountRequirementError:
        raise
    except asyncio.TimeoutError as exc:
        raise RuntimeError("timeout: Telegram не ответил при проверке контактов") from exc
    except RPCError as exc:
        if exc.__class__.__name__ == "FrozenMethodInvalidError":
            raise RuntimeError("Аккаунт заморожен Telegram, проверка контактов недоступна") from exc
        raise RuntimeError(f"Не удалось проверить контакты: {exc.__class__.__name__}") from exc


async def check_chat_count_limit(client: TelegramClient, *, max_chats: int = 4, pacer: TelegramActionPacer | None = None) -> int:
    """Reject accounts with more than ``max_chats`` dialogs, loading only the threshold."""
    try:
        if pacer:
            await pacer.wait_turn("chat_count_check")
        dialogs = await asyncio.wait_for(
            client.get_dialogs(limit=max_chats + 1),
            timeout=PRIVATE_CHECK_TIMEOUT_SECONDS,
        )
        count = len(dialogs)
        logger.info("Refresh chat count check loaded | count_at_least=%s | limit=%s", count, max_chats)
        if count > max_chats:
            raise AccountRequirementError("chat_count_limit", "В аккаунте 5+ чатов")
        return count
    except asyncio.TimeoutError as exc:
        raise RuntimeError("timeout: Telegram не ответил при проверке чатов") from exc
    except RPCError as exc:
        if exc.__class__.__name__ == "FrozenMethodInvalidError":
            raise RuntimeError("\u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u0437\u0430\u043c\u043e\u0440\u043e\u0436\u0435\u043d Telegram, \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u0447\u0430\u0442\u043e\u0432 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430") from exc
        raise RuntimeError(f"\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u0440\u043e\u0432\u0435\u0440\u0438\u0442\u044c \u043a\u043e\u043b-\u0432\u043e \u0447\u0430\u0442\u043e\u0432: {exc.__class__.__name__}") from exc

class SourceOpenTransientError(RuntimeError):
    """Source .session could not be opened due to a transient connection error."""

class PreReauthTransientError(RuntimeError):
    """Transient connection error before account reauthorization starts."""

class SessionRefresher:
    def __init__(
        self,
        api_id: int,
        api_hash: str,
        output_dir: str,
        client_options: dict | None = None,
        *,
        target_2fa_password: str = "",
        account_semaphore: asyncio.Semaphore | None = None,
        reauth_method: str = "code",
        qr_logout_delay_seconds: float = 8.0,
        new_session_app_version: str = "7.3.5 x64",
        remove_2fa_after_reauth: bool = False,
    ):
        self.api_id = api_id
        self.api_hash = api_hash
        self.output_dir = os.path.abspath(output_dir)
        self.client_options = client_options or {}
        self.target_2fa_password = target_2fa_password
        self.account_semaphore = account_semaphore
        self.reauth_method = self._normalize_reauth_method(reauth_method)
        self.qr_logout_delay_seconds = max(0.0, float(qr_logout_delay_seconds))
        self.new_session_app_version = str(new_session_app_version or "7.3.5 x64").strip() or "7.3.5 x64"
        self.remove_2fa_after_reauth = bool(remove_2fa_after_reauth)
        self.proxy_settings: dict | None = None
        self.proxy_pool: list[dict] = []
        self.staging_root = DATA_DIR / "resell_refresh_staging"
        self._active_proxy: contextvars.ContextVar[dict | None] = contextvars.ContextVar("resell_active_proxy", default=None)
        self._action_pacer = TelegramActionPacer()
        os.makedirs(self.output_dir, exist_ok=True)
        self.staging_root.mkdir(parents=True, exist_ok=True)
        logger.info(
            "Resell refresher Telethon runtime | version=%s | layer=%s | method=%s",
            telethon.__version__,
            getattr(alltlobjects, "LAYER", "unknown"),
            self.reauth_method,
        )

    @staticmethod
    def _normalize_reauth_method(value: object) -> str:
        method = str(value or "code").strip().casefold()
        return method if method in {"code", "qr"} else "code"

    def set_proxy(self, proxy: object | None) -> None:
        """Set the parsed proxy/pool used only by this refresher instance."""
        proxies: list[dict] = []
        if isinstance(proxy, dict) and isinstance(proxy.get("proxies"), list):
            proxies = [dict(item) for item in proxy["proxies"] if isinstance(item, dict) and item]
        elif isinstance(proxy, list):
            proxies = [dict(item) for item in proxy if isinstance(item, dict) and item]
        elif isinstance(proxy, dict) and proxy:
            proxies = [dict(proxy)]
        self.proxy_pool = proxies
        self.proxy_settings = proxies[0] if proxies else None

    def _select_proxy_for_index(self, proxy_index: int = 0) -> dict | None:
        if not self.proxy_pool:
            return None
        return dict(self.proxy_pool[int(proxy_index or 0) % len(self.proxy_pool)])

    def _next_proxy_index(self, proxy_index: int = 0) -> int:
        current = int(proxy_index or 0)
        if len(self.proxy_pool) <= 1:
            return current
        return current + 1

    def _proxy_slot_number(self, proxy_index: int = 0) -> int:
        if not self.proxy_pool:
            return 0
        return (int(proxy_index or 0) % len(self.proxy_pool)) + 1

    def _current_proxy_settings(self) -> dict | None:
        active_proxy = self._active_proxy.get(None)
        if active_proxy:
            return active_proxy
        return self.proxy_settings

    def activate_proxy_for_index(self, proxy_index: int = 0):
        selected_proxy = self._select_proxy_for_index(proxy_index)
        return self._active_proxy.set(selected_proxy)

    def reset_active_proxy(self, token) -> None:
        self._active_proxy.reset(token)

    @staticmethod
    def _clean_json_string(data: dict, *keys: str) -> str:
        for key in keys:
            value = data.get(key)
            if value is None:
                continue
            text = str(value).strip()
            if text:
                return text
        return ""

    def _source_client_profile_from_json(self, data: dict) -> tuple[int, str, dict]:
        merged = flattened_source_json(data)
        api_id = require_supported_source_api_id(merged)
        api_hash = self.api_hash
        raw_api_hash = next(
            (merged[key] for key in ("app_hash", "api_hash", "appHash", "apiHash") if merged.get(key) not in (None, "")),
            None,
        )
        parsed_api_hash = str(raw_api_hash or "").strip()
        if parsed_api_hash:
            api_hash = parsed_api_hash
        else:
            logger.info(
                "Refresh source JSON API hash missing, using configured hash | api_id=%s",
                api_id,
            )
        profile = {
            "device_model": self._clean_json_string(data, "device_model", "device") or "Desktop",
            "system_version": self._clean_json_string(data, "system_version", "sdk", "SDK") or "Windows 11",
            "app_version": self._clean_json_string(data, "app_version") or "7.3.5 x64",
            "lang_code": "en",
            "system_lang_code": "en-US",
            "receive_updates": False,
        }
        return api_id, api_hash, profile

    def _build_client(
        self,
        session_path: str,
        device_profile: dict | None = None,
        *,
        api_id: int | None = None,
        api_hash: str | None = None,
    ) -> TelegramClient:
        # Keep language English on every client. Source sessions may reuse the
        # uploaded JSON API/device identity; replacement sessions use our managed profile.
        options = {
            "device_model": "Desktop",
            "system_version": "Windows 11",
            "app_version": "7.3.5 x64",
            "lang_code": "en",
            "system_lang_code": "en-US",
            "receive_updates": False,
        }
        options.update(self.client_options)
        if device_profile:
            options.update(
                {
                    "device_model": str(device_profile.get("device_model") or options["device_model"]),
                    "system_version": str(device_profile.get("system_version") or options["system_version"]),
                    "app_version": str(device_profile.get("app_version") or options["app_version"]),
                    "lang_code": "en",
                    "system_lang_code": "en-US",
                    "receive_updates": False,
                }
            )
        client_api_id = int(api_id or self.api_id)
        client_api_hash = str(api_hash or self.api_hash)
        proxy_settings = self._current_proxy_settings()
        if proxy_settings:
            from shopbot.proxy_utils import build_telegram_client

            client = build_telegram_client(
                session_path,
                client_api_id,
                client_api_hash,
                proxy_settings,
                device_model=str(options.get("device_model", "Desktop")),
                system_version=str(options.get("system_version", "Windows 11")),
                app_version=str(options.get("app_version", "7.3.5 x64")),
                lang_code="en",
                system_lang_code="en-US",
                receive_updates=False,
            )
        else:
            client = TelegramClient(session_path, client_api_id, client_api_hash, **options)
        self._apply_official_lang_pack(client, client_api_id)
        return client

    @staticmethod
    def _apply_official_lang_pack(client: TelegramClient, api_id: int) -> None:
        """Telethon hardcodes lang_pack='', but official Desktop uses 'tdesktop'."""
        if int(api_id or 0) != 2040:
            return
        init_request = getattr(client, "_init_request", None)
        if init_request is not None and hasattr(init_request, "lang_pack"):
            init_request.lang_pack = "tdesktop"

    def _opentele_client_options(self) -> dict:
        options = {
            "timeout": 12,
            "request_retries": 6,
            "connection_retries": 6,
            "retry_delay": 1,
            "auto_reconnect": True,
        }
        proxy_settings = self._current_proxy_settings()
        if proxy_settings:
            from shopbot.proxy_utils import telegram_client_proxy_kwargs

            options.update(telegram_client_proxy_kwargs(proxy_settings))
        return options

    async def _reserve_batch_phone_if_needed(
        self,
        phone: object,
        label: object,
        batch_phone_lock: asyncio.Lock | None = None,
        batch_phone_labels: dict[str, str] | None = None,
    ) -> None:
        if batch_phone_lock is None or batch_phone_labels is None:
            return
        phone_key = self._normalize_phone_key(phone)
        if not phone_key:
            return
        clean_label = str(label or "account")
        async with batch_phone_lock:
            first_label = batch_phone_labels.get(phone_key)
            if first_label and first_label != clean_label:
                raise RuntimeError(
                    f"\u041f\u043e\u0432\u0442\u043e\u0440 \u043d\u043e\u043c\u0435\u0440\u0430 \u0442\u0435\u043b\u0435\u0444\u043e\u043d\u0430 \u0432 \u044d\u0442\u043e\u0439 \u0437\u0430\u043b\u0438\u0432\u043a\u0435: {clean_label} \u043f\u043e\u0432\u0442\u043e\u0440\u044f\u0435\u0442 {first_label}"
                )
            batch_phone_labels[phone_key] = clean_label

    @staticmethod
    def _is_retryable_code_login_error(exc: Exception) -> bool:
        raw = f"{exc.__class__.__name__} {exc}".casefold()
        hard_fail_markers = (
            "password",
            "checkpassword",
            "2fa",
            "twofactor",
            "fresh",
            "свеж",
            "flood",
            "заморож",
            "frozen",
        )
        if any(marker in raw for marker in hard_fail_markers):
            return False
        retryable_markers = (
            "phonecodeexpired",
            "phone_code_expired",
            "phonecodeinvalid",
            "phone_code_invalid",
            "phonecodeempty",
            "timeout",
            "timed out",
            "server closed",
            "connection",
            "disconnected",
            "temporarily",
            "rpc_call_fail",
        )
        return any(marker in raw for marker in retryable_markers)

    @staticmethod
    def _is_retryable_transient_error(exc: Exception) -> bool:
        raw = f"{exc.__class__.__name__} {exc}".casefold()
        # Retry only transport/no-response failures. Real account rejections
        # must not be repeated, otherwise we create extra Telegram activity.
        if "@leomatchbot" in raw and "не ответил" in raw:
            return True
        hard_fail_markers = (
            "accountrequirementerror",
            "requirements_failed",
            "5+",
            "допустимо не более",
            "существующую анкету",
            "spambot/ограничение",
            "не дал создать канал",
            "flood",
            "frozen",
            "заморож",
            "password",
            "checkpassword",
            "2fa",
            "fresh",
            "свеж",
            "not authorized",
            "не авторизована",
            "authkeyunregistered",
            "auth_key_unregistered",
            "session_revoked",
            "user_deactivated",
            "sqlite",
        )
        if any(marker in raw for marker in hard_fail_markers):
            return False
        retryable_markers = (
            "timeouterror",
            "timeout",
            "timed out",
            "не ответил",
            "incompletereaderror",
            "bytes read on a total",
            "invalid response buffer",
            "too short",
            "invalid new nonce hash",
            "eoferror",
            "server closed",
            "connection",
            "disconnected",
            "connectionreseterror",
            "connectionabortederror",
            "broken pipe",
            "network is unreachable",
            "host unreachable",
            "temporarily",
            "rpc_call_fail",
        )
        return any(marker in raw for marker in retryable_markers)

    @staticmethod
    def _is_retryable_source_open_error(exc: Exception) -> bool:
        raw = f"{exc.__class__.__name__} {exc}".casefold()
        hard_fail_markers = (
            "not authorized",
            "\u043d\u0435 \u0430\u0432\u0442\u043e\u0440\u0438\u0437\u043e\u0432\u0430\u043d\u0430",
            "authkeyunregistered",
            "auth_key_unregistered",
            "session_revoked",
            "user_deactivated",
            "database disk image is malformed",
            "file is not a database",
            "sqlite",
        )
        if any(marker in raw for marker in hard_fail_markers):
            return False
        retryable_markers = (
            "incompletereaderror",
            "bytes read on a total",
            "server closed",
            "connection",
            "disconnected",
            "timeout",
            "timed out",
            "cannot send requests while disconnected",
            "invalid response buffer",
            "too short",
            "invalid new nonce hash",
            "eoferror",
            "connectionreseterror",
            "connectionabortederror",
            "broken pipe",
            "network is unreachable",
            "host unreachable",
            "rpc_call_fail",
        )
        return any(marker in raw for marker in retryable_markers)

    @staticmethod
    def _is_deferred_batch_retry_error(exc: Exception, friendly_error: str = "") -> bool:
        raw = f"{exc.__class__.__name__} {exc} {friendly_error}".casefold()
        hard_fail_markers = (
            "not authorized",
            "\u043d\u0435 \u0430\u0432\u0442\u043e\u0440\u0438\u0437\u043e\u0432\u0430\u043d\u0430",
            "authkeyunregistered",
            "auth_key_unregistered",
            "session_revoked",
            "user_deactivated",
            "database disk image is malformed",
            "file is not a database",
            "sqlite",
            "password",
            "checkpassword",
            "2fa",
            "frozen",
            "flood",
            "fresh",
        )
        if any(marker in raw for marker in hard_fail_markers):
            return False
        retryable_markers = (
            "incompletereaderror",
            "bytes read on a total",
            "invalid response buffer",
            "too short",
            "invalid new nonce hash",
            "eoferror",
            "connectionreseterror",
            "connectionabortederror",
            "broken pipe",
            "network is unreachable",
            "host unreachable",
            "server closed",
            "connection",
            "disconnected",
            "timeout",
            "timed out",
            "temporarily",
            "rpc_call_fail",
        )
        return any(marker in raw for marker in retryable_markers)

    def _refresh_account_timeout_seconds(self) -> int:
        return REFRESH_ACCOUNT_TIMEOUT_SECONDS * max(1, len(self.proxy_pool))

    def _source_open_proxy_indices(self, proxy_index: int = 0) -> list[int | None]:
        if not self.proxy_pool:
            return [None]
        base = int(proxy_index or 0)
        return [base + offset for offset in range(len(self.proxy_pool))]

    async def _ensure_proxy_reconnected(
        self,
        proxy_settings: dict | None,
        *,
        label: object,
        proxy_index: int,
        proxy_pos: int,
        proxy_total: int,
        attempt: int,
        api_id: int,
        api_hash: str,
    ) -> None:
        if not proxy_settings:
            return
        from shopbot.proxy_utils import check_proxy_connectivity

        logger.info(
            "Refresh source proxy reconnect started | label=%s | attempt=%s | proxy=%s/%s | host=%s | port=%s",
            label,
            attempt,
            proxy_pos,
            proxy_total,
            proxy_settings.get("host") or "-",
            proxy_settings.get("port") or "-",
        )
        result = await check_proxy_connectivity(
            int(api_id or self.api_id),
            str(api_hash or self.api_hash),
            proxy_settings,
            timeout=12,
            device_model="Desktop",
            system_version="Windows 11",
            app_version=self.new_session_app_version,
            lang_code="en",
            system_lang_code="en-US",
        )
        logger.info(
            "Refresh source proxy reconnect ok | label=%s | attempt=%s | proxy_index=%s | latency_ms=%s",
            label,
            attempt,
            self._proxy_slot_number(proxy_index),
            int(result.get("latency_ms", 0) or 0),
        )

    async def _open_source_session_with_retries(
        self,
        session_path: str,
        source_device_profile: dict,
        *,
        api_id: int,
        api_hash: str,
        label: object = None,
        proxy_index: int = 0,
        force_proxy_reconnect: bool = False,
    ):
        last_exc: Exception | None = None
        label_text = label or Path(session_path).stem
        proxy_indices = self._source_open_proxy_indices(proxy_index)
        proxy_total = max(1, len(proxy_indices))
        total_attempts = proxy_total * SOURCE_OPEN_ATTEMPTS_PER_PROXY
        global_attempt = 0

        for proxy_pos, active_proxy_index in enumerate(proxy_indices, start=1):
            proxy_token = None
            selected_proxy = None
            proxy_had_connection_error = bool(force_proxy_reconnect)
            if active_proxy_index is not None:
                selected_proxy = self._select_proxy_for_index(active_proxy_index)
                proxy_token = self.activate_proxy_for_index(active_proxy_index)
                logger.info(
                    "Refresh source session open proxy slot started | label=%s | proxy=%s/%s | host=%s | port=%s",
                    label_text,
                    self._proxy_slot_number(active_proxy_index),
                    len(self.proxy_pool),
                    selected_proxy.get("host") if selected_proxy else "-",
                    selected_proxy.get("port") if selected_proxy else "-",
                )
            try:
                for attempt in range(1, SOURCE_OPEN_ATTEMPTS_PER_PROXY + 1):
                    global_attempt += 1
                    client = None
                    try:
                        if selected_proxy and active_proxy_index is not None and proxy_had_connection_error:
                            await self._ensure_proxy_reconnected(
                                selected_proxy,
                                label=label_text,
                                proxy_index=active_proxy_index,
                                proxy_pos=proxy_pos,
                                proxy_total=proxy_total,
                                attempt=attempt,
                                api_id=api_id,
                                api_hash=api_hash,
                            )
                        client = self._build_client(
                            session_path,
                            source_device_profile,
                            api_id=api_id,
                            api_hash=api_hash,
                        )
                        logger.info(
                            "Refresh source session open started | label=%s | attempt=%s/%s | total_attempt=%s/%s | proxy=%s/%s",
                            label_text,
                            attempt,
                            SOURCE_OPEN_ATTEMPTS_PER_PROXY,
                            global_attempt,
                            total_attempts,
                            proxy_pos,
                            proxy_total,
                        )
                        await asyncio.wait_for(client.connect(), timeout=15)
                        await self._ensure_connected(client, f"old_initial_{proxy_pos}_{attempt}")
                        if not await asyncio.wait_for(client.is_user_authorized(), timeout=10):
                            raise RuntimeError("Переданная .session не авторизована")
                        await self._action_pacer.wait_turn("source_get_me")
                        await self._ensure_connected(client, f"source_get_me_{proxy_pos}_{attempt}")
                        me = await asyncio.wait_for(client.get_me(), timeout=10)
                        if global_attempt > 1:
                            logger.info(
                                "Refresh source session open recovered | account_id=%s | label=%s | attempt=%s/%s | total_attempt=%s/%s | proxy=%s/%s",
                                getattr(me, "id", "-"),
                                label_text,
                                attempt,
                                SOURCE_OPEN_ATTEMPTS_PER_PROXY,
                                global_attempt,
                                total_attempts,
                                proxy_pos,
                                proxy_total,
                            )
                        return client, me
                    except Exception as exc:
                        last_exc = exc
                        if client is not None:
                            with suppress(Exception):
                                await client.disconnect()
                        retryable = self._is_retryable_source_open_error(exc)
                        if not retryable:
                            raise
                        proxy_had_connection_error = True
                        if attempt >= SOURCE_OPEN_ATTEMPTS_PER_PROXY:
                            logger.info(
                                "Refresh source session open proxy slot exhausted | label=%s | proxy=%s/%s | attempts=%s | error=%s | message=%s",
                                label_text,
                                proxy_pos,
                                proxy_total,
                                SOURCE_OPEN_ATTEMPTS_PER_PROXY,
                                exc.__class__.__name__,
                                str(exc),
                            )
                            break
                        delay = min(SOURCE_OPEN_RETRY_MAX_DELAY_SECONDS, SOURCE_OPEN_RETRY_BASE_DELAY_SECONDS * attempt)
                        logger.info(
                            "Refresh source session open retry scheduled | label=%s | attempt=%s/%s | total_attempt=%s/%s | proxy=%s/%s | delay=%.1f | error=%s | message=%s",
                            label_text,
                            attempt,
                            SOURCE_OPEN_ATTEMPTS_PER_PROXY,
                            global_attempt,
                            total_attempts,
                            proxy_pos,
                            proxy_total,
                            delay,
                            exc.__class__.__name__,
                            str(exc),
                        )
                        await asyncio.sleep(delay)
            finally:
                if proxy_token is not None:
                    self.reset_active_proxy(proxy_token)

        if last_exc:
            raise SourceOpenTransientError(str(last_exc) or last_exc.__class__.__name__) from last_exc
        raise RuntimeError("Source session open failed without exception")

    async def _run_with_transient_retries(self, operation: str, account_id: int, func):
        last_exc: Exception | None = None
        for attempt in range(1, TRANSIENT_OPERATION_MAX_ATTEMPTS + 1):
            try:
                result = await func()
                if attempt > 1:
                    logger.info(
                        "Refresh transient operation recovered | account_id=%s | operation=%s | attempt=%s/%s",
                        account_id,
                        operation,
                        attempt,
                        TRANSIENT_OPERATION_MAX_ATTEMPTS,
                    )
                return result
            except Exception as exc:
                last_exc = exc
                if attempt >= TRANSIENT_OPERATION_MAX_ATTEMPTS or not self._is_retryable_transient_error(exc):
                    raise
                delay = min(3.0, TRANSIENT_RETRY_BASE_DELAY_SECONDS * attempt)
                logger.info(
                    "Refresh transient operation retry scheduled | account_id=%s | operation=%s | attempt=%s/%s | delay=%.1f | error=%s | message=%s",
                    account_id,
                    operation,
                    attempt,
                    TRANSIENT_OPERATION_MAX_ATTEMPTS,
                    delay,
                    exc.__class__.__name__,
                    str(exc),
                )
                await asyncio.sleep(delay)
        if last_exc:
            raise last_exc
        raise RuntimeError(f"Transient operation failed without exception: {operation}")

    @staticmethod
    def _is_disconnected_operation_error(exc: Exception) -> bool:
        raw = f"{exc.__class__.__name__} {exc}".casefold()
        return (
            "cannot send requests while disconnected" in raw
            or "disconnected" in raw
            or "server closed" in raw
            or "connectionreseterror" in raw
            or "connectionabortederror" in raw
            or "broken pipe" in raw
        )

    async def _safe_read_call(
        self,
        client: TelegramClient,
        stage: str,
        account_id: object,
        func,
        *,
        timeout: float | None = None,
    ):
        """Run a read-only Telegram call with reconnect/retry.

        This helper is intentionally for idempotent reads only. Login, code
        requests, 2FA changes, device resets and logout remain explicit and
        are not blindly repeated.
        """
        last_exc: Exception | None = None
        for attempt in range(1, TRANSIENT_OPERATION_MAX_ATTEMPTS + 1):
            try:
                await self._ensure_connected(client, stage)
                logger.info(
                    "Refresh read call started | account_id=%s | stage=%s | attempt=%s/%s",
                    account_id,
                    stage,
                    attempt,
                    TRANSIENT_OPERATION_MAX_ATTEMPTS,
                )
                if timeout is None:
                    result = await func()
                else:
                    result = await asyncio.wait_for(func(), timeout=timeout)
                if attempt > 1:
                    logger.info(
                        "Refresh read call recovered | account_id=%s | stage=%s | attempt=%s/%s",
                        account_id,
                        stage,
                        attempt,
                        TRANSIENT_OPERATION_MAX_ATTEMPTS,
                    )
                return result
            except Exception as exc:
                last_exc = exc
                retryable = self._is_deferred_batch_retry_error(exc) or self._is_disconnected_operation_error(exc)
                if attempt >= TRANSIENT_OPERATION_MAX_ATTEMPTS or not retryable:
                    raise
                delay = min(3.0, TRANSIENT_RETRY_BASE_DELAY_SECONDS * attempt)
                logger.info(
                    "Refresh read call retry scheduled | account_id=%s | stage=%s | attempt=%s/%s | delay=%.1f | error=%s | message=%s",
                    account_id,
                    stage,
                    attempt,
                    TRANSIENT_OPERATION_MAX_ATTEMPTS,
                    delay,
                    exc.__class__.__name__,
                    str(exc),
                )
                with suppress(Exception):
                    await client.disconnect()
                await asyncio.sleep(delay)
        if last_exc:
            raise last_exc
        raise RuntimeError(f"Read call failed without exception: {stage}")

    async def _refresh_with_global_slot(self, session_path: str, json_path: str, **checks) -> tuple[str, str | None, dict]:
        """Run one account through refresh, respecting the bot-wide capacity."""
        if self.account_semaphore is None:
            return await self._refresh_session(session_path, json_path, **checks)
        label = Path(session_path).stem
        logger.info("Refresh account waiting for global slot | label=%s", label)
        async with self.account_semaphore:
            started_at = time.monotonic()
            logger.info("Refresh account acquired global slot | label=%s", label)
            try:
                return await self._refresh_session(session_path, json_path, **checks)
            finally:
                logger.info("Refresh account released global slot | label=%s | duration_ms=%s", label, int((time.monotonic() - started_at) * 1000))

    async def process_zip(self, zip_path: str, *, check_spam_block_enabled: bool = True, check_leomatchbot_enabled: bool = True, check_blacklist_enabled: bool = True, check_chat_count_enabled: bool = True, check_contact_count_enabled: bool = True) -> tuple[str, str | None]:
        logger.info("Refresh single archive started | path=%s | spam_check=%s | leomatch_check=%s | proxy=%s", os.path.basename(zip_path), check_spam_block_enabled, check_leomatchbot_enabled, bool(self.proxy_pool))
        if not zipfile.is_zipfile(zip_path):
            raise ValueError("Файл не является ZIP-архивом")
        temp_dir = tempfile.mkdtemp(prefix="session_refresh_")
        session_path = None
        try:
            source_session, json_path, session_arcname, json_arcname = self._extract_required_files(zip_path, temp_dir)
            session_path, warning, account = await self._refresh_with_global_slot(
                source_session,
                json_path,
                check_spam_block_enabled=check_spam_block_enabled,
                check_leomatchbot_enabled=check_leomatchbot_enabled,
                check_blacklist_enabled=check_blacklist_enabled,
                check_chat_count_enabled=check_chat_count_enabled,
                check_contact_count_enabled=check_contact_count_enabled,
            )
            logger.info("Refresh single session returned | session=%s | warning=%s", os.path.basename(session_path), bool(warning))
            logger.info("Refresh single archive create started | session=%s", os.path.basename(session_path))
            result_archive = self._create_result_archive(session_path, json_path, account=account, session_arcname=session_arcname, json_arcname=json_arcname)
            logger.info("Refresh single archive completed | output=%s | warning=%s", os.path.basename(result_archive), bool(warning))
            return result_archive, warning
        finally:
            if session_path:
                self.delete_session_files(session_path)
            shutil.rmtree(temp_dir, ignore_errors=True)

    @staticmethod
    def _normalize_phone_key(value: object) -> str:
        return "".join(char for char in str(value or "") if char.isdigit())

    @classmethod
    def _json_phone_key(cls, json_path: str) -> str:
        try:
            with open(json_path, encoding="utf-8") as json_file:
                payload = json.load(json_file)
        except Exception:
            return ""
        if not isinstance(payload, dict):
            return ""
        for key in ("phone", "phone_number", "number", "account_phone"):
            phone_key = cls._normalize_phone_key(payload.get(key))
            if phone_key:
                return phone_key
        return ""

    def _reject_duplicate_json_phones(self, pairs: list[dict]) -> list[dict]:
        first_by_phone: dict[str, str] = {}
        accepted_pairs: list[dict] = []
        duplicate_results: list[dict] = []
        for pair in pairs:
            phone_key = self._json_phone_key(pair["json_path"])
            if not phone_key:
                accepted_pairs.append(pair)
                continue
            pair["json_phone_key"] = phone_key
            first_label = first_by_phone.get(phone_key)
            if first_label:
                duplicate_results.append({
                    **pair,
                    "ok": False,
                    "status": "duplicate_phone",
                    "error": f"Повтор номера телефона в этом ZIP: {pair.get('label')} повторяет {first_label}",
                })
                logger.info(
                    "Refresh batch duplicate JSON phone rejected | label=%s | first_label=%s | phone=%s",
                    pair.get("label"),
                    first_label,
                    self._mask_phone(phone_key),
                )
                continue
            first_by_phone[phone_key] = str(pair.get("label") or "account")
            accepted_pairs.append(pair)
        pairs[:] = accepted_pairs
        return duplicate_results

    def _reject_duplicate_result_phones(self, results: list[dict]) -> None:
        first_by_phone: dict[str, dict] = {}
        for result in results:
            if not result.get("ok"):
                continue
            account = result.get("account") or {}
            phone_key = self._normalize_phone_key(account.get("phone"))
            if not phone_key:
                continue
            first = first_by_phone.get(phone_key)
            if not first:
                first_by_phone[phone_key] = result
                continue
            self.delete_session_files(str(result.get("new_session_path") or ""))
            self._delete_staged_result(result)
            result["ok"] = False
            result["status"] = "duplicate_phone"
            result["error"] = f"\u041f\u043e\u0432\u0442\u043e\u0440 \u043d\u043e\u043c\u0435\u0440\u0430 \u0442\u0435\u043b\u0435\u0444\u043e\u043d\u0430 \u0432 \u044d\u0442\u043e\u0439 \u0437\u0430\u043b\u0438\u0432\u043a\u0435: {result.get('label')} \u043f\u043e\u0432\u0442\u043e\u0440\u044f\u0435\u0442 {first.get('label')}"
            logger.info(
                "Refresh batch duplicate phone rejected | label=%s | first_label=%s | phone=%s",
                result.get("label"),
                first.get("label"),
                self._mask_phone(account.get("phone")),
            )

    async def process_zip_batch(self, zip_path: str, *, check_spam_block_enabled: bool = True, check_leomatchbot_enabled: bool = True, check_blacklist_enabled: bool = True, check_chat_count_enabled: bool = True, check_contact_count_enabled: bool = True, max_parallel: int = MAX_BATCH_PARALLEL) -> tuple[str, list[dict]]:
        """Refresh up to 100 session/JSON pairs from one ZIP concurrently."""
        logger.info("Refresh batch archive started | path=%s | spam_check=%s | leomatch_check=%s | proxy=%s | max_parallel=%s", os.path.basename(zip_path), check_spam_block_enabled, check_leomatchbot_enabled, bool(self.proxy_pool), max_parallel)
        if not zipfile.is_zipfile(zip_path):
            raise ValueError("Файл не является ZIP-архивом")
        temp_dir = tempfile.mkdtemp(prefix="session_refresh_batch_")
        try:
            pairs = self._extract_session_json_pairs(zip_path, temp_dir)
            duplicate_phone_results = self._reject_duplicate_json_phones(pairs)
            logger.info("Refresh batch pairs extracted | count=%s | duplicate_json_phones=%s", len(pairs), len(duplicate_phone_results))
            concurrency = max(1, min(max_parallel, MAX_BATCH_PARALLEL, len(pairs)))
            semaphore = asyncio.Semaphore(concurrency)
            risk_guard = RefreshBatchRiskGuard()
            batch_phone_lock = asyncio.Lock()
            staging_dir = self._create_batch_staging_dir(zip_path)
            staging_lock = asyncio.Lock()
            staging_used_arcnames: set[str] = set()
            batch_phone_labels: dict[str, str] = {}
            for pair in pairs:
                json_phone_key = str(pair.get("json_phone_key") or "")
                if json_phone_key:
                    batch_phone_labels.setdefault(json_phone_key, str(pair.get("label") or "account"))
            logger.info(
                "Refresh batch staging prepared | path=%s | count=%s",
                str(staging_dir),
                len(pairs),
            )

            async def refresh_pair(pair: dict, index: int, *, proxy_index: int | None = None, force_proxy_reconnect: bool = False) -> dict:
                async with semaphore:
                    session_path = None
                    active_proxy_index = index if proxy_index is None else int(proxy_index)
                    stagger = min((index % concurrency) * BATCH_START_STAGGER_SECONDS, MAX_BATCH_START_STAGGER_SECONDS)
                    if stagger > 0:
                        await asyncio.sleep(stagger)
                    await risk_guard.wait_if_needed(pair.get("label"))
                    logger.info("Refresh pair started | label=%s", pair.get("label"))
                    try:
                        logger.info(
                            "Refresh pair guarded run started | label=%s | timeout=%s",
                            pair.get("label"),
                            self._refresh_account_timeout_seconds(),
                        )
                        session_path, warning, account = await asyncio.wait_for(
                            self._refresh_with_global_slot(
                                pair["session_path"],
                                pair["json_path"],
                                check_spam_block_enabled=check_spam_block_enabled,
                                check_leomatchbot_enabled=check_leomatchbot_enabled,
                                check_blacklist_enabled=check_blacklist_enabled,
                                check_chat_count_enabled=check_chat_count_enabled,
                                check_contact_count_enabled=check_contact_count_enabled,
                                batch_label=pair.get("label"),
                                batch_phone_lock=batch_phone_lock,
                                batch_phone_labels=batch_phone_labels,
                                proxy_index=active_proxy_index,
                                force_proxy_reconnect=force_proxy_reconnect,
                            ),
                            timeout=self._refresh_account_timeout_seconds(),
                        )
                        logger.info("Refresh pair completed | label=%s | warning=%s", pair.get("label"), bool(warning))
                        result = {**pair, "ok": True, "new_session_path": session_path, "warning": warning, "account": account, "proxy_index": active_proxy_index}
                        async with staging_lock:
                            self._store_staged_batch_result(staging_dir, result, staging_used_arcnames)
                        return result
                    except asyncio.CancelledError as exc:
                        task = asyncio.current_task()
                        if task is not None and task.cancelling():
                            raise
                        friendly_error = "Переавторизация была отменена Telegram/Telethon во время обработки аккаунта. Аккаунт не принят."
                        logger.info("Refresh pair cancelled by Telegram/Telethon | label=%s | error=%s | friendly=%s", pair.get("label"), exc.__class__.__name__, friendly_error)
                        return {
                            **pair,
                            "ok": False,
                            "status": "cancelled",
                            "error": friendly_error,
                            "proxy_index": active_proxy_index,
                        }
                    except Exception as exc:
                        friendly_error = self._friendly_refresh_error(exc)
                        await risk_guard.record_failure(exc, pair.get("label"), friendly_error)
                        retryable_transient = isinstance(exc, (SourceOpenTransientError, PreReauthTransientError))
                        logger.info("Refresh pair failed | label=%s | error=%s | message=%s | friendly=%s | pre_reauth_transient=%s", pair.get("label"), exc.__class__.__name__, str(exc), friendly_error, retryable_transient)
                        return {
                            **pair,
                            "ok": False,
                            "status": "source_open_transient" if isinstance(exc, SourceOpenTransientError) else ("pre_reauth_transient" if isinstance(exc, PreReauthTransientError) else getattr(exc, "status", "failed")),
                            "error": friendly_error,
                            "reason_code": str(getattr(exc, "reason_code", "") or ""),
                            "retryable_transient": retryable_transient,
                            "proxy_index": active_proxy_index,
                        }

            refreshed_results = await asyncio.gather(*(refresh_pair(pair, index) for index, pair in enumerate(pairs)))
            results = duplicate_phone_results + list(refreshed_results)
            retry_results = [result for result in results if result.get("retryable_transient") and not result.get("ok")]
            if retry_results:
                logger.info("Refresh batch deferred pre-reauth retry started | count=%s", len(retry_results))

                async def run_deferred_retry_pass(retry_candidates: list[dict], *, pass_name: str, max_concurrency: int, item_delay: float) -> list[dict]:
                    retry_pairs = [
                        {
                            key: result[key]
                            for key in ("label", "session_path", "json_path", "session_arcname", "json_arcname", "json_phone_key", "proxy_index")
                            if key in result
                        }
                        for result in retry_candidates
                    ]
                    retry_concurrency = max(1, min(max_concurrency, concurrency, len(retry_pairs)))
                    retry_semaphore = asyncio.Semaphore(retry_concurrency)

                    async def retry_pair(pair: dict, index: int) -> dict:
                        async with retry_semaphore:
                            if index:
                                await asyncio.sleep(min(item_delay * index, 3.0))
                            original_proxy_index = int(pair.get("proxy_index", index) or 0)
                            retry_proxy_index = self._next_proxy_index(original_proxy_index)
                            logger.info(
                                "Refresh deferred pre-reauth retry pair started | pass=%s | label=%s | original_proxy=%s | retry_proxy=%s | pool_size=%s",
                                pass_name,
                                pair.get("label"),
                                self._proxy_slot_number(original_proxy_index),
                                self._proxy_slot_number(retry_proxy_index),
                                len(self.proxy_pool),
                            )
                            return await refresh_pair(
                                pair,
                                index,
                                proxy_index=retry_proxy_index,
                                force_proxy_reconnect=True,
                            )

                    return await asyncio.gather(*(retry_pair(pair, index) for index, pair in enumerate(retry_pairs)))

                second_results = await run_deferred_retry_pass(
                    retry_results,
                    pass_name="retry_1",
                    max_concurrency=3,
                    item_delay=0.4,
                )
                by_label = {str(result.get("label")): result for result in second_results}
                results = [by_label.get(str(result.get("label")), result) for result in results]
                logger.info("Refresh batch deferred pre-reauth retry completed | pass=retry_1 | retried=%s | recovered=%s", len(second_results), sum(1 for result in second_results if result.get("ok")))

                final_retry_results = [result for result in second_results if result.get("retryable_transient") and not result.get("ok")]
                if final_retry_results:
                    logger.info("Refresh batch final pre-reauth retry started | count=%s", len(final_retry_results))
                    await asyncio.sleep(1.5)
                    final_results = await run_deferred_retry_pass(
                        final_retry_results,
                        pass_name="retry_2",
                        max_concurrency=2,
                        item_delay=0.8,
                    )
                    by_label = {str(result.get("label")): result for result in final_results}
                    results = [by_label.get(str(result.get("label")), result) for result in results]
                    logger.info("Refresh batch final pre-reauth retry completed | retried=%s | recovered=%s", len(final_results), sum(1 for result in final_results if result.get("ok")))
            self._reject_duplicate_result_phones(results)
            result_archive = os.path.join(temp_dir, "refreshed_sessions.zip")
            with zipfile.ZipFile(result_archive, "w", zipfile.ZIP_DEFLATED) as archive:
                used_arcnames: set[str] = set()
                for result in results:
                    label = result["label"]
                    if result["ok"]:
                        session_arcname = self._unique_arcname(
                            result.get("staged_session_arcname") or result.get("session_arcname") or f"{label}.session",
                            used_arcnames,
                            label,
                        )
                        json_arcname = self._unique_arcname(
                            result.get("staged_json_arcname") or result.get("json_arcname") or f"{label}.json",
                            used_arcnames,
                            label,
                        )
                        staged_session_path = result.get("staged_session_path")
                        staged_json_path = result.get("staged_json_path")
                        if staged_session_path and staged_json_path and os.path.exists(str(staged_session_path)) and os.path.exists(str(staged_json_path)):
                            archive.write(str(staged_session_path), arcname=session_arcname)
                            archive.write(str(staged_json_path), arcname=json_arcname)
                        else:
                            self._write_result_json(result["json_path"], result["account"], session_arcname)
                            archive.write(result["new_session_path"], arcname=session_arcname)
                            archive.write(result["json_path"], arcname=json_arcname)
            output_path = os.path.join(self.output_dir, f"batch_{next(tempfile._get_candidate_names())}.zip")
            shutil.copy2(result_archive, output_path)
            logger.info(
                "Refresh batch archive completed | output=%s | staging=%s | total=%s | ok=%s | failed=%s",
                os.path.basename(output_path),
                str(staging_dir),
                len(results),
                sum(1 for result in results if result.get("ok")),
                sum(1 for result in results if not result.get("ok")),
            )
            return output_path, results
        finally:
            for path in Path(temp_dir).glob("*.session"):
                self.delete_session_files(str(path))
            shutil.rmtree(temp_dir, ignore_errors=True)

    def _create_batch_staging_dir(self, zip_path: str) -> Path:
        source_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(zip_path).stem)[:40] or "batch"
        folder_name = f"{datetime.now():%Y%m%d_%H%M%S}_{source_stem}_{next(tempfile._get_candidate_names())}"
        staging_dir = self.staging_root / folder_name
        staging_dir.mkdir(parents=True, exist_ok=False)
        return staging_dir

    def _store_staged_batch_result(self, staging_dir: Path, result: dict, used_arcnames: set[str]) -> None:
        label = str(result.get("label") or "account")
        session_arcname = self._unique_arcname(result.get("session_arcname") or f"{label}.session", used_arcnames, label)
        json_arcname = self._unique_arcname(result.get("json_arcname") or f"{Path(session_arcname).stem}.json", used_arcnames, label)
        staged_session_path = staging_dir / session_arcname
        staged_json_path = staging_dir / json_arcname
        shutil.copy2(str(result["new_session_path"]), staged_session_path)
        self._write_result_json(str(staged_json_path), result["account"], session_arcname)
        result["staged_session_path"] = str(staged_session_path)
        result["staged_json_path"] = str(staged_json_path)
        result["staged_session_arcname"] = session_arcname
        result["staged_json_arcname"] = json_arcname
        logger.info(
            "Refresh pair staged | label=%s | session=%s | json=%s | dir=%s",
            label,
            session_arcname,
            json_arcname,
            str(staging_dir),
        )

    @staticmethod
    def _delete_staged_result(result: dict) -> None:
        for key in ("staged_session_path", "staged_json_path"):
            path = result.get(key)
            if not path:
                continue
            with suppress(FileNotFoundError):
                os.remove(str(path))

    def _validate_batch_zip_members(self, zip_path: str) -> int:
        with zipfile.ZipFile(zip_path) as archive:
            members = [member for member in archive.infolist() if not member.is_dir()]
            if not members:
                raise ValueError("\u005a\u0049\u0050 \u043d\u0435 \u0441\u043e\u0434\u0435\u0440\u0436\u0438\u0442 \u0444\u0430\u0439\u043b\u043e\u0432")
            if sum(member.file_size for member in members) > 200 * 1024 * 1024 or any(member.file_size > MAX_MEMBER_SIZE for member in members):
                raise ValueError("\u005a\u0049\u0050 \u0441\u043b\u0438\u0448\u043a\u043e\u043c \u0431\u043e\u043b\u044c\u0448\u043e\u0439")
            grouped: dict[str, set[str]] = {}
            for member in members:
                path = PurePosixPath(member.filename)
                file_type = stat.S_IFMT(member.external_attr >> 16)
                if path.is_absolute() or ".." in path.parts or file_type == stat.S_IFLNK:
                    raise ValueError("\u005a\u0049\u0050 \u0441\u043e\u0434\u0435\u0440\u0436\u0438\u0442 \u043d\u0435\u0434\u043e\u043f\u0443\u0441\u0442\u0438\u043c\u044b\u0439 \u043f\u0443\u0442\u044c")
                suffix = path.suffix.lower()
                if suffix not in {".session", ".json"}:
                    raise ValueError("\u0412 \u005a\u0049\u0050 \u0440\u0430\u0437\u0440\u0435\u0448\u0435\u043d\u044b \u0442\u043e\u043b\u044c\u043a\u043e .session \u0438 .json \u0444\u0430\u0439\u043b\u044b")
                key = path.stem.casefold()
                item = grouped.setdefault(key, set())
                if suffix in item:
                    raise ValueError(f"\u0412 \u005a\u0049\u0050 \u0435\u0441\u0442\u044c \u043f\u043e\u0432\u0442\u043e\u0440 \u0444\u0430\u0439\u043b\u0430 \u0434\u043b\u044f \u043f\u0430\u0440\u044b {path.stem}")
                item.add(suffix)
            total = len(grouped)
            if total > MAX_BATCH_ACCOUNTS:
                raise ValueError(f"\u0412 \u043e\u0434\u043d\u043e\u043c \u005a\u0049\u0050 \u0434\u043e\u043f\u0443\u0441\u0442\u0438\u043c\u043e \u043d\u0435 \u0431\u043e\u043b\u0435\u0435 {MAX_BATCH_ACCOUNTS} \u0430\u043a\u043a\u0430\u0443\u043d\u0442\u043e\u0432. \u041e\u0442\u043f\u0440\u0430\u0432\u044c\u0442\u0435 \u0430\u0440\u0445\u0438\u0432 \u0434\u043e {MAX_BATCH_ACCOUNTS} session/json \u043f\u0430\u0440.")
            for key, suffixes in grouped.items():
                if suffixes != {".session", ".json"}:
                    raise ValueError(f"\u0414\u043b\u044f {key} \u043d\u0443\u0436\u043d\u0430 \u043f\u0430\u0440\u0430 .session \u0438 .json")
            return total

    def _extract_session_json_pairs(self, zip_path: str, temp_dir: str) -> list[dict]:
        with zipfile.ZipFile(zip_path) as archive:
            members = [member for member in archive.infolist() if not member.is_dir()]
            if not members:
                raise ValueError("ZIP не содержит файлов")
            if sum(member.file_size for member in members) > 200 * 1024 * 1024 or any(member.file_size > MAX_MEMBER_SIZE for member in members):
                raise ValueError("ZIP слишком большой")
            grouped: dict[str, dict] = {}
            for member in members:
                path = PurePosixPath(member.filename)
                file_type = stat.S_IFMT(member.external_attr >> 16)
                if path.is_absolute() or ".." in path.parts or file_type == stat.S_IFLNK:
                    raise ValueError("ZIP содержит недопустимый путь")
                suffix = path.suffix.lower()
                if suffix not in {".session", ".json"}:
                    raise ValueError("В ZIP разрешены только .session и .json файлы")
                key = path.stem.casefold()
                item = grouped.setdefault(key, {"label": path.stem})
                if suffix in item:
                    raise ValueError(f"В ZIP есть повтор файла для пары {path.stem}")
                item[suffix] = member
            if len(grouped) > MAX_BATCH_ACCOUNTS:
                raise ValueError(f"В одном ZIP допустимо не более {MAX_BATCH_ACCOUNTS} аккаунтов")
            pairs = []
            for index, item in enumerate(grouped.values(), 1):
                if ".session" not in item or ".json" not in item:
                    raise ValueError(f"Для {item['label']} нужна пара .session и .json")
                original_label = item["label"]
                safe_temp_label = f"{index}_{re.sub(r'[^A-Za-z0-9._-]+', '_', original_label)[:72] or 'account'}"
                session_path = os.path.join(temp_dir, f"{safe_temp_label}.session")
                json_path = os.path.join(temp_dir, f"{safe_temp_label}.json")
                session_arcname = PurePosixPath(item[".session"].filename).name
                json_arcname = PurePosixPath(item[".json"].filename).name
                for member, destination in ((item[".session"], session_path), (item[".json"], json_path)):
                    with archive.open(member) as source, open(destination, "wb") as target:
                        shutil.copyfileobj(source, target)
                pairs.append({
                    "label": original_label,
                    "session_path": session_path,
                    "json_path": json_path,
                    "session_arcname": session_arcname,
                    "json_arcname": json_arcname,
                })
            return pairs
    def _extract_required_files(self, zip_path: str, temp_dir: str) -> tuple[str, str, str, str]:
        with zipfile.ZipFile(zip_path) as archive:
            files = [member for member in archive.infolist() if not member.is_dir()]
            if len(files) != 2:
                raise ValueError("В ZIP должны быть ровно один .session и один .json файл")
            if sum(member.file_size for member in files) > MAX_ARCHIVE_SIZE or any(member.file_size > MAX_MEMBER_SIZE for member in files):
                raise ValueError("Архив слишком большой")

            session_members, json_members = [], []
            for member in files:
                path = PurePosixPath(member.filename)
                file_type = stat.S_IFMT(member.external_attr >> 16)
                if path.is_absolute() or ".." in path.parts or file_type == stat.S_IFLNK:
                    raise ValueError("ZIP содержит недопустимый путь")
                if path.suffix.lower() == ".session":
                    session_members.append(member)
                elif path.suffix.lower() == ".json":
                    json_members.append(member)
                else:
                    raise ValueError("В ZIP разрешены только .session и .json файлы")
            if len(session_members) != 1 or len(json_members) != 1:
                raise ValueError("В ZIP должны быть ровно один .session и один .json файл")

            session_path = os.path.join(temp_dir, "source.session")
            json_path = os.path.join(temp_dir, "account.json")
            for member, destination in ((session_members[0], session_path), (json_members[0], json_path)):
                with archive.open(member) as source, open(destination, "wb") as target:
                    shutil.copyfileobj(source, target)
            session_arcname = PurePosixPath(session_members[0].filename).name
            json_arcname = PurePosixPath(json_members[0].filename).name
        return session_path, json_path, session_arcname, json_arcname

    async def _refresh_session(
        self,
        session_path: str,
        json_path: str,
        *,
        check_spam_block_enabled: bool = True,
        check_leomatchbot_enabled: bool = True,
        check_blacklist_enabled: bool = True,
        check_chat_count_enabled: bool = True,
        check_contact_count_enabled: bool = True,
        proxy_index: int = 0,
        force_proxy_reconnect: bool = False,
        batch_label: object = None,
        batch_phone_lock: asyncio.Lock | None = None,
        batch_phone_labels: dict[str, str] | None = None,
    ) -> tuple[str, str | None, dict]:
        try:
            with open(json_path, encoding="utf-8") as json_file:
                data = json.load(json_file)
        except json.JSONDecodeError as exc:
            raise ValueError("JSON-файл повреждён или имеет неверный формат") from exc
        if not isinstance(data, dict):
            raise ValueError("JSON должен содержать объект с параметрами аккаунта")
        session_path = str(ensure_telethon_compatible_session_file(session_path))
        password_2fa = None
        for key in ("password", "2FA", "2fa", "2fa_password", "twofa_password", "twoFA", "twofa", "cloud_password"):
            value = data.get(key)
            if value is None or value is False or value == 0:
                continue
            if isinstance(value, str):
                value = value.strip()
                if not value or value.casefold() in {"false", "null", "none", "no", "off", "0", "true", "yes", "on"}:
                    continue
                password_2fa = value
                break
            if isinstance(value, bool):
                # Exporters often use twoFA/twofa as a boolean flag, not as the password.
                continue
            logger.info(
                "Refresh ignored non-string 2FA JSON value | key=%s | value_type=%s",
                key,
                type(value).__name__,
            )
        source_api_id, source_api_hash, source_device_profile = self._source_client_profile_from_json(data)
        old_client = None
        new_client = None
        new_session_path = None
        success = False
        source_auth_destroyed = False
        source_session_invalidated = False
        source_authorizations_clean = False
        allow_pre_reauth_retry = False
        selected_proxy = self._select_proxy_for_index(proxy_index)
        proxy_token = self.activate_proxy_for_index(proxy_index)
        if selected_proxy:
            logger.info(
                "Refresh proxy selected | label=%s | proxy_index=%s | pool_size=%s | host=%s | port=%s",
                batch_label or Path(session_path).stem,
                self._proxy_slot_number(proxy_index),
                len(self.proxy_pool),
                selected_proxy.get("host") or "-",
                selected_proxy.get("port") or "-",
            )
            if force_proxy_reconnect:
                logger.info(
                    "Refresh proxy fresh reconnect requested | label=%s | proxy_index=%s | pool_size=%s | host=%s | port=%s",
                    batch_label or Path(session_path).stem,
                    self._proxy_slot_number(proxy_index),
                    len(self.proxy_pool),
                    selected_proxy.get("host") or "-",
                    selected_proxy.get("port") or "-",
                )
                await asyncio.sleep(0.35)
        try:
            old_client, old_me = await self._open_source_session_with_retries(
                session_path,
                source_device_profile,
                api_id=source_api_id,
                api_hash=source_api_hash,
                label=batch_label or Path(session_path).stem,
                proxy_index=proxy_index,
                force_proxy_reconnect=force_proxy_reconnect,
            )
            logger.info("Refresh authorized source session | account_id=%s | username=%s | phone=%s", old_me.id, getattr(old_me, "username", None) or "-", self._mask_phone(old_me.phone))
            if not old_me.phone:
                raise RuntimeError("Не удалось получить номер из авторизованной сессии")
            require_russian_resell_phone(old_me.phone)
            logger.info("Refresh phone country accepted | account_id=%s | country=ru", old_me.id)
            allow_pre_reauth_retry = True
            await self._reserve_batch_phone_if_needed(
                old_me.phone,
                batch_label or Path(session_path).stem,
                batch_phone_lock,
                batch_phone_labels,
            )
            if check_blacklist_enabled:
                logger.info("Refresh check started | account_id=%s | check=blocklist", old_me.id)
                await self._run_with_transient_retries("blocklist", old_me.id, lambda: check_blocklist_limit(old_client, pacer=self._action_pacer))
                logger.info("Refresh check passed | account_id=%s | check=blocklist", old_me.id)
            if check_contact_count_enabled:
                logger.info("Refresh check started | account_id=%s | check=contact_count", old_me.id)
                await self._run_with_transient_retries("contact_count", old_me.id, lambda: check_contact_count_limit(old_client, pacer=self._action_pacer))
                logger.info("Refresh check passed | account_id=%s | check=contact_count", old_me.id)
            if check_chat_count_enabled:
                logger.info("Refresh check started | account_id=%s | check=chat_count", old_me.id)
                await self._run_with_transient_retries("chat_count", old_me.id, lambda: check_chat_count_limit(old_client, pacer=self._action_pacer))
                logger.info("Refresh check passed | account_id=%s | check=chat_count", old_me.id)
            if check_spam_block_enabled:
                logger.info("Refresh check started | account_id=%s | check=spam_channel", old_me.id)
                await check_spam_block(old_client, pacer=self._action_pacer, channel_title=old_me.phone)
                logger.info("Refresh check passed | account_id=%s | check=spam_channel", old_me.id)
            if check_leomatchbot_enabled:
                logger.info("Refresh check started | account_id=%s | check=leomatchbot", old_me.id)
                await self._run_with_transient_retries("leomatchbot", old_me.id, lambda: check_leomatchbot_first_start(old_client, pacer=self._action_pacer))
                logger.info("Refresh check passed | account_id=%s | check=leomatchbot", old_me.id)
            if not check_spam_block_enabled and not check_leomatchbot_enabled:
                logger.info("Refresh external checks skipped | account_id=%s", old_me.id)

            # Do not revoke other devices until every account-quality check has passed.
            allow_pre_reauth_retry = False
            await self._prepare_source_authorizations(old_client, old_me.id)
            source_authorizations_clean = True

            new_session_path = self._new_session_path(old_me.id)
            new_device_profile = random_desktop_profile()
            new_device_profile["app_version"] = self.new_session_app_version
            new_client = self._build_client(new_session_path, new_device_profile)
            logger.info("Refresh new session prepared | account_id=%s | device=%s | system=%s | app=%s | proxy=%s", old_me.id, new_device_profile.get("device_model"), new_device_profile.get("system_version"), new_device_profile.get("app_version"), bool(self.proxy_pool))
            if self.reauth_method != "code":
                await self._action_pacer.pause("before_new_connect", minimum=0.2, jitter=0.15)
            await asyncio.wait_for(new_client.connect(), timeout=15)
            await self._ensure_connected(new_client, "new_initial")
            logger.info("Refresh authorization method selected | account_id=%s | method=%s", old_me.id, self.reauth_method)
            new_client = await self._authorize_new_session(old_client, new_client, old_me, password_2fa, session_path, new_session_path, new_device_profile, source_api_id, source_api_hash, source_device_profile)

            await self._action_pacer.wait_turn("new_get_me")
            new_me = await self._safe_read_call(new_client, "new_get_me", old_me.id, lambda: new_client.get_me(), timeout=10)

            if new_me.id != old_me.id:
                raise RuntimeError("Новая сессия авторизовала другой аккаунт")

            # Verify the saved file with a fresh client before touching the old session.
            if self.reauth_method != "code":
                await self._action_pacer.pause("before_session_verify", minimum=0.2, jitter=0.15)
            await new_client.disconnect()
            new_client = self._build_client(new_session_path, new_device_profile)
            if self.reauth_method != "code":
                await self._action_pacer.pause("before_verify_connect", minimum=0.2, jitter=0.15)
            await asyncio.wait_for(new_client.connect(), timeout=15)
            await self._ensure_connected(new_client, "verify_session")
            await self._action_pacer.wait_turn("verify_authorized")
            if not await self._safe_read_call(new_client, "verify_authorized", old_me.id, lambda: new_client.is_user_authorized(), timeout=10):
                raise RuntimeError("Созданный файл новой сессии не авторизован")
            await self._action_pacer.wait_turn("verify_get_me")
            verified_me = await self._safe_read_call(new_client, "verify_get_me", old_me.id, lambda: new_client.get_me(), timeout=10)

            if verified_me.id != old_me.id:
                raise RuntimeError("Проверка нового файла сессии вернула другой аккаунт")

            if self.remove_2fa_after_reauth:
                await self._ensure_connected(new_client, "2fa_remove")
                removed_2fa = await remove_account_2fa(new_client, password_2fa or "", pacer=self._action_pacer)
                if removed_2fa:
                    logger.info("Refresh 2FA removed after reauthorization | account_id=%s", old_me.id)
            elif self.target_2fa_password.strip():
                await self._ensure_connected(new_client, "2fa_update")
                await update_account_2fa(
                    new_client,
                    self.target_2fa_password,
                    password_2fa or "",
                    pacer=self._action_pacer,
                )
                logger.info("Refresh 2FA updated after reauthorization | account_id=%s", old_me.id)

            warning = None
            if self.reauth_method == "qr":
                logger.info("Refresh QR stabilization pause before source cleanup | account_id=%s | seconds=%s", old_me.id, self.qr_logout_delay_seconds)
                await asyncio.sleep(self.qr_logout_delay_seconds)
            if self.reauth_method == "qr":
                source_auth_destroyed = await self._destroy_source_auth_key_after_success(old_client, old_me.id)
                if source_auth_destroyed:
                    source_session_invalidated = await self._verify_source_session_invalidated(session_path, source_api_id, source_api_hash, source_device_profile, old_me.id)
            else:
                await self._logout_source_after_success(old_client, old_me.id)
            if self.reauth_method == "qr":
                logger.info("Refresh QR reopening new session before final verify | account_id=%s", old_me.id)
                with suppress(Exception):
                    await new_client.disconnect()
                await self._action_pacer.pause("before_qr_final_reopen", minimum=0.8, jitter=0.3)
                new_client = self._build_client(new_session_path, new_device_profile)

                if not await self._safe_read_call(new_client, "qr_final_reopen_authorized", old_me.id, lambda: new_client.is_user_authorized(), timeout=10):
                    raise RuntimeError("QR-переавторизация создала новую сессию, но после выхода старой новая сессия стала неавторизованной. Аккаунт не принят.")
                reopened_me = await self._safe_read_call(new_client, "qr_final_reopen_get_me", old_me.id, lambda: new_client.get_me(), timeout=10)
                if int(getattr(reopened_me, "id", 0) or 0) != int(old_me.id):
                    raise RuntimeError("QR-переавторизация после переоткрытия вернула другой аккаунт. Аккаунт не принят.")
                logger.info("Refresh QR reopened new session verified alive | account_id=%s", old_me.id)
            await self._verify_final_authorizations(
                new_client,
                old_me.id,
                source_auth_destroyed=source_auth_destroyed,
                source_session_invalidated=source_session_invalidated,
                source_authorizations_clean=source_authorizations_clean,
            )
            success = True
            account = {
                "phone": verified_me.phone or old_me.phone or "",
                "user_id": int(verified_me.id),
                "username": verified_me.username or None,
                "first_name": verified_me.first_name or None,
                "last_name": verified_me.last_name or None,
                "device": new_device_profile.get("device_model") or "Desktop",
                "sdk": new_device_profile.get("system_version") or "Windows 11",
                "app_version": new_device_profile.get("app_version") or "7.3.5 x64",
            }
            actual_2fa_password = "" if self.remove_2fa_after_reauth else ((self.target_2fa_password or "").strip() or (password_2fa or "").strip())
            if actual_2fa_password:
                account["twoFA"] = actual_2fa_password
                account["twofa_password"] = actual_2fa_password
            logger.info("Refresh session completed | account_id=%s | warning=%s", old_me.id, bool(warning))
            return new_session_path, warning, account
        except Exception as exc:
            if allow_pre_reauth_retry and self._is_deferred_batch_retry_error(exc):
                raise PreReauthTransientError(str(exc) or exc.__class__.__name__) from exc
            raise
        finally:
            if new_client:
                await new_client.disconnect()
            if old_client:
                await old_client.disconnect()
            if new_session_path and not success:
                self.delete_session_files(new_session_path)
            self.reset_active_proxy(proxy_token)

    async def _authorize_new_session(
        self,
        old_client: TelegramClient,
        new_client: TelegramClient,
        old_me,
        password_2fa: str | None,
        source_session_path: str,
        new_session_path: str,
        new_device_profile: dict,
        source_api_id: int,
        source_api_hash: str,
        source_device_profile: dict,
    ) -> TelegramClient:
        if self.reauth_method == "qr":
            return await self._authorize_new_session_by_qr(
                old_client,
                new_client,
                old_me,
                password_2fa,
                source_session_path,
                new_session_path,
                new_device_profile,
                source_api_id,
                source_api_hash,
                source_device_profile,
            )
        await self._authorize_new_session_by_code(old_client, new_client, old_me, password_2fa)
        return new_client
    async def _authorize_new_session_by_code(
        self,
        old_client: TelegramClient,
        new_client: TelegramClient,
        old_me,
        password_2fa: str | None,
    ) -> None:
        last_exc: Exception | None = None
        for attempt in range(1, CODE_LOGIN_MAX_ATTEMPTS + 1):
            try:
                code, phone_code_hash = await self._request_and_receive_code(
                    old_client,
                    new_client,
                    old_me.phone,
                    timeout=CODE_LOGIN_ATTEMPT_TIMEOUT_SECONDS,
                )
                logger.info(
                    "Refresh login code received | account_id=%s | attempt=%s/%s",
                    old_me.id,
                    attempt,
                    CODE_LOGIN_MAX_ATTEMPTS,
                )
                try:
                    await self._action_pacer.wait_turn("sign_in")
                    await self._ensure_connected(new_client, "sign_in")
                    await asyncio.wait_for(new_client.sign_in(phone=old_me.phone, code=code, phone_code_hash=phone_code_hash), timeout=LOGIN_RPC_TIMEOUT_SECONDS)
                except SessionPasswordNeededError:
                    if not password_2fa:
                        logger.info("Refresh rejected | account_id=%s | reason=needs_2fa", old_me.id)
                        raise TwoFactorDataMissingError(
                            "Account rejected: 2FA is enabled but no password was supplied in JSON"
                        )
                    await self._action_pacer.wait_turn("sign_in_2fa")
                    await self._ensure_connected(new_client, "sign_in_2fa")
                    await asyncio.wait_for(new_client.sign_in(password=password_2fa), timeout=LOGIN_RPC_TIMEOUT_SECONDS)
                logger.info(
                    "Refresh code authorization completed | account_id=%s | attempt=%s/%s",
                    old_me.id,
                    attempt,
                    CODE_LOGIN_MAX_ATTEMPTS,
                )
                return
            except (RuntimeError, RPCError, asyncio.TimeoutError) as exc:
                last_exc = exc
                if attempt >= CODE_LOGIN_MAX_ATTEMPTS or not self._is_retryable_code_login_error(exc):
                    raise
                delay = min(3.0, TRANSIENT_RETRY_BASE_DELAY_SECONDS * attempt)
                logger.info(
                    "Refresh code authorization retry scheduled | account_id=%s | attempt=%s/%s | delay=%.1f | error=%s | message=%s",
                    old_me.id,
                    attempt,
                    CODE_LOGIN_MAX_ATTEMPTS,
                    delay,
                    exc.__class__.__name__,
                    str(exc),
                )
                with suppress(Exception):
                    await new_client.disconnect()
                await asyncio.sleep(delay)
                await self._ensure_connected(new_client, f"code_retry_{attempt}")
        if last_exc:
            raise last_exc
        raise RuntimeError("Code authorization failed without exception")
    @staticmethod
    def _load_opentele_classes():
        try:
            from opentele2.api import APIData
            from opentele2.tl import TelegramClient as OpenTeleClient
            return APIData, OpenTeleClient, "opentele2"
        except ImportError:
            from opentele.api import APIData
            from opentele.tl import TelegramClient as OpenTeleClient
            return APIData, OpenTeleClient, "opentele"

    @classmethod
    def _build_opentele_api(cls, api_id: int, api_hash: str, device_profile: dict, unique_id: str):
        APIData, _, _ = cls._load_opentele_classes()

        parsed_api_id = int(api_id or 0)
        return APIData(
            parsed_api_id,
            str(api_hash or ""),
            device_model=str(device_profile.get("device_model") or device_profile.get("device") or "Desktop"),
            system_version=str(device_profile.get("system_version") or device_profile.get("sdk") or "Windows 11"),
            app_version=str(device_profile.get("app_version") or "7.3.5 x64"),
            lang_code="en",
            system_lang_code="en-US",
            lang_pack="tdesktop" if parsed_api_id == 2040 else "",
        )

    async def _authorize_new_session_by_qr(
        self,
        old_client: TelegramClient,
        new_client: TelegramClient,
        old_me,
        password_2fa: str | None,
        source_session_path: str,
        new_session_path: str,
        new_device_profile: dict,
        source_api_id: int,
        source_api_hash: str,
        source_device_profile: dict,
    ) -> TelegramClient:
        """Authorize the replacement session through opentele's official QR flow."""
        try:
            _, OpenTeleClient, opentele_backend = self._load_opentele_classes()
        except ImportError as exc:
            raise RuntimeError("QR-переавторизация недоступна: в окружении не установлена библиотека opentele2/opentele. Установите зависимости из shopbot/requirements.txt или переключите RESELL_REAUTH_METHOD=code.") from exc

        # opentele owns both clients during this step. Disconnect regular
        # Telethon wrappers so the SQLite files are not opened by two clients.
        with suppress(Exception):
            await new_client.disconnect()
        with suppress(Exception):
            await old_client.disconnect()

        old_open_client = None
        qr_new_client = None
        try:
            source_api = self._build_opentele_api(source_api_id, source_api_hash, source_device_profile, source_session_path)
            target_api = self._build_opentele_api(self.api_id, self.api_hash, new_device_profile, new_session_path)

            opentele_client_options = self._opentele_client_options()
            old_open_client = OpenTeleClient(source_session_path, api=source_api, **opentele_client_options)
            await self._action_pacer.wait_turn("opentele_qr_source_connect")
            await asyncio.wait_for(old_open_client.connect(), timeout=15)
            if not await asyncio.wait_for(old_open_client.is_user_authorized(), timeout=10):
                raise RuntimeError("QR-переавторизация невозможна: исходная сессия не авторизована.")

            logger.info(
                "Refresh opentele QR login started | account_id=%s | backend=%s | proxy=%s | source_api_id=%s | target_api_id=%s | target_device=%s | target_system=%s | target_app=%s",
                old_me.id,
                opentele_backend,
                bool(self.proxy_pool),
                source_api_id,
                self.api_id,
                new_device_profile.get("device_model") or "Desktop",
                new_device_profile.get("system_version") or "Windows 11",
                new_device_profile.get("app_version") or "7.3.5 x64",
            )
            await self._action_pacer.wait_turn("opentele_qr_login_to_new_client")
            qr_new_client = await asyncio.wait_for(
                old_open_client.QRLoginToNewClient(
                    session=new_session_path,
                    api=target_api,
                    password=password_2fa or None,
                    **opentele_client_options,
                ),
                timeout=90,
            )
            await qr_new_client.connect()
            if not await asyncio.wait_for(qr_new_client.is_user_authorized(), timeout=10):
                raise RuntimeError("QR-переавторизация не авторизовала новую сессию.")
            qr_me = await asyncio.wait_for(qr_new_client.get_me(), timeout=10)
            if int(getattr(qr_me, "id", 0) or 0) != int(old_me.id):
                raise RuntimeError("QR-переавторизация вернула другой аккаунт. Аккаунт не принят.")
            logger.info("Refresh opentele QR authorization completed | account_id=%s", old_me.id)
        finally:
            if qr_new_client is not None:
                with suppress(Exception):
                    await qr_new_client.disconnect()
            if old_open_client is not None:
                with suppress(Exception):
                    await old_open_client.disconnect()

        return self._build_client(new_session_path, new_device_profile)


    @staticmethod
    def _friendly_refresh_error(exc: Exception) -> str:
        raw = str(exc) or exc.__class__.__name__
        exc_name = exc.__class__.__name__
        raw_lower = raw.casefold()
        if exc_name in {"AuthKeyUnregisteredError", "AuthKeyNotFound", "UnauthorizedError"} or "key is not registered" in raw_lower:
            return "\u0421\u0435\u0441\u0441\u0438\u044f \u043d\u0435\u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0442\u0435\u043b\u044c\u043d\u0430: Telegram \u043d\u0435 \u043f\u0440\u0438\u043d\u044f\u043b auth key. \u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u043d\u0435 \u043f\u0435\u0440\u0435\u0430\u0432\u0442\u043e\u0440\u0438\u0437\u043e\u0432\u044b\u0432\u0430\u043b\u0441\u044f, \u0441\u0442\u0430\u0440\u0430\u044f .session \u0431\u043e\u0442\u043e\u043c \u043d\u0435 \u0437\u0430\u0432\u0435\u0440\u0448\u0430\u043b\u0430\u0441\u044c."
        if isinstance(exc, PreReauthTransientError):
            return "\u0412\u0440\u0435\u043c\u0435\u043d\u043d\u044b\u0439 \u043e\u0431\u0440\u044b\u0432 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u044f \u043a Telegram/\u043f\u0440\u043e\u043a\u0441\u0438 \u0432\u043e \u0432\u0440\u0435\u043c\u044f \u043f\u0440\u043e\u0432\u0435\u0440\u043e\u043a \u0430\u043a\u043a\u0430\u0443\u043d\u0442\u0430. \u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u043d\u0435 \u043f\u0440\u0438\u043d\u044f\u0442, \u043f\u043e\u043f\u0440\u043e\u0431\u0443\u0439\u0442\u0435 \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u044c."
        if "bytes read on a total" in raw_lower or "incompletereaderror" in raw_lower or "invalid response buffer" in raw_lower or "too short" in raw_lower or "invalid new nonce hash" in raw_lower or "eoferror" in raw_lower or "connectionreseterror" in raw_lower or "connectionabortederror" in raw_lower or "broken pipe" in raw_lower or "network is unreachable" in raw_lower or "host unreachable" in raw_lower:
            return "\u0412\u0440\u0435\u043c\u0435\u043d\u043d\u044b\u0439 \u043e\u0431\u0440\u044b\u0432 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u044f \u043a Telegram/\u043f\u0440\u043e\u043a\u0441\u0438 \u043f\u0440\u0438 \u0447\u0442\u0435\u043d\u0438\u0438 .session. \u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u043d\u0435 \u043f\u0440\u0438\u043d\u044f\u0442, \u043f\u043e\u043f\u0440\u043e\u0431\u0443\u0439\u0442\u0435 \u043f\u043e\u0432\u0442\u043e\u0440\u0438\u0442\u044c."
        if "database disk image is malformed" in raw_lower or "file is not a database" in raw_lower or "sqlite" in raw_lower:
            return "\u0424\u0430\u0439\u043b .session \u043f\u043e\u0432\u0440\u0435\u0436\u0434\u0451\u043d \u0438\u043b\u0438 \u043d\u0435 \u044f\u0432\u043b\u044f\u0435\u0442\u0441\u044f \u043a\u043e\u0440\u0440\u0435\u043a\u0442\u043d\u043e\u0439 Telethon/Pyrogram .session. \u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u043d\u0435 \u043f\u0440\u0438\u043d\u044f\u0442."
        if "cannot connect" in raw_lower or "connection to telegram failed" in raw_lower or "bad auth_key_id" in raw_lower:
            return "Не удалось создать новую Telegram-сессию: Telegram/прокси оборвал подключение во время QR/tdata-переавторизации. Аккаунт не принят, старая сессия ботом не завершалась."
        if "all available options" in raw_lower or "resendcoderequest" in raw_lower:
            return "Telegram исчерпал способы отправки кода для номера. Аккаунт не принят; повторять лучше позже или через QR-переавторизацию."
        if "cannot send requests while disconnected" in raw_lower:
            return "\u041a\u043b\u0438\u0435\u043d\u0442 Telegram \u043e\u0442\u043a\u043b\u044e\u0447\u0438\u043b\u0441\u044f \u0432\u043e \u0432\u0440\u0435\u043c\u044f \u043e\u043f\u0435\u0440\u0430\u0446\u0438\u0438. \u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u043d\u0435 \u043f\u0440\u0438\u043d\u044f\u0442, \u043f\u0435\u0440\u0435\u0430\u0432\u0442\u043e\u0440\u0438\u0437\u0430\u0446\u0438\u044f \u043d\u0435 \u0437\u0430\u0432\u0435\u0440\u0448\u0435\u043d\u0430."
        if "frozenmethodinvalid" in raw_lower or "frozen" in raw_lower:
            return "\u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u0437\u0430\u043c\u043e\u0440\u043e\u0436\u0435\u043d Telegram, \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0430 \u043d\u0435\u0434\u043e\u0441\u0442\u0443\u043f\u043d\u0430"
        return raw

    async def _prepare_source_authorizations(self, old_client: TelegramClient, account_id: int) -> int:
        """Leave only the uploaded source authorization active.

        The source session remains current while every other authorization is
        reset. A fresh authorization list must then contain exactly that one
        current session before a replacement session can be created.
        """
        await self._action_pacer.wait_turn("source_authorizations_initial")
        result = await self._safe_read_call(old_client, "source_authorizations_initial", account_id, lambda: old_client(GetAuthorizationsRequest()), timeout=10)

        authorizations = list(getattr(result, "authorizations", []) or [])
        current = [authorization for authorization in authorizations if getattr(authorization, "current", False)]
        total = len(authorizations)
        logger.info("Refresh source authorizations loaded | account_id=%s | total=%s | current=%s", account_id, total, len(current))

        if len(current) != 1:
            raise RuntimeError("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043e\u0434\u043d\u043e\u0437\u043d\u0430\u0447\u043d\u043e \u043e\u043f\u0440\u0435\u0434\u0435\u043b\u0438\u0442\u044c \u0437\u0430\u0433\u0440\u0443\u0436\u0435\u043d\u043d\u0443\u044e \u0441\u0435\u0441\u0441\u0438\u044e \u0441\u0440\u0435\u0434\u0438 \u0443\u0441\u0442\u0440\u043e\u0439\u0441\u0442\u0432 \u0430\u043a\u043a\u0430\u0443\u043d\u0442\u0430")
        source_hash = int(getattr(current[0], "hash", 0) or 0)
        logger.info("Refresh source current authorization captured | account_id=%s | auth_hash=%s", account_id, source_hash or "-")
        if total <= 1:
            return source_hash

        try:
            await self._action_pacer.wait_turn("source_reset_other_authorizations")
            await self._ensure_connected(old_client, "source_reset_other_authorizations")
            # Telegram applies this atomically and keeps the calling (source)
            # authorization alive. Per-hash reset can invalidate copied or
            # stale session keys during an authorization-list change.
            await old_client(ResetAuthorizationsRequest())
        except FreshResetAuthorisationForbiddenError as exc:
            logger.info("Refresh source authorization reset blocked for fresh session | account_id=%s", account_id)
            raise RuntimeError("\u0421\u0435\u0441\u0441\u0438\u044f \u0435\u0449\u0451 \u0441\u043b\u0438\u0448\u043a\u043e\u043c \u0441\u0432\u0435\u0436\u0430\u044f. \u041f\u043e\u043f\u0440\u043e\u0431\u0443\u0439\u0442\u0435 \u0441\u043d\u043e\u0432\u0430 \u0447\u0435\u0440\u0435\u0437 24 \u0447\u0430\u0441\u0430.") from exc
        except Exception as exc:
            logger.warning(
                "Refresh source authorization reset failed | account_id=%s | error=%s",
                account_id,
                exc.__class__.__name__,
            )
            raise RuntimeError("Could not reset other account devices; refresh was not continued.") from exc

        await self._action_pacer.wait_turn("source_authorizations_verify")
        verified = await self._safe_read_call(old_client, "source_authorizations_verify", account_id, lambda: old_client(GetAuthorizationsRequest()), timeout=10)

        remaining = list(getattr(verified, "authorizations", []) or [])
        remaining_current = [authorization for authorization in remaining if getattr(authorization, "current", False)]
        if len(remaining) != 1 or len(remaining_current) != 1:
            logger.warning(
                "Refresh source authorizations are not clean after reset | account_id=%s | before=%s | reset=%s | remaining=%s | current=%s",
                account_id,
                total,
                total - 1,
                len(remaining),
                len(remaining_current),
            )
            raise RuntimeError(
                "\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u0441\u0431\u0440\u043e\u0441\u0438\u0442\u044c \u0432\u0441\u0435 \u043f\u043e\u0441\u0442\u043e\u0440\u043e\u043d\u043d\u0438\u0435 \u0443\u0441\u0442\u0440\u043e\u0439\u0441\u0442\u0432\u0430. \u041f\u0435\u0440\u0435\u0430\u0432\u0442\u043e\u0440\u0438\u0437\u0430\u0446\u0438\u044f \u043d\u0435 \u043f\u0440\u043e\u0434\u043e\u043b\u0436\u0435\u043d\u0430."
            )

        source_hash = int(getattr(remaining_current[0], "hash", 0) or 0)
        logger.info(
            "Refresh source authorizations reset and verified | account_id=%s | before=%s | reset=%s | auth_hash=%s",
            account_id,
            total,
            total - 1,
            source_hash or "-",
        )
        return source_hash


    async def _logout_source_after_success(self, old_client: TelegramClient, account_id: int) -> None:
        try:
            await self._action_pacer.wait_turn("source_logout_after_success")
            await self._ensure_connected(old_client, "source_logout_after_success")
            logger.info("Refresh source session logout started | account_id=%s", account_id)
            await asyncio.wait_for(old_client.log_out(), timeout=20)
            logger.info("Refresh source session logged out after success | account_id=%s", account_id)
        except asyncio.CancelledError:
            # Telethon may surface auth.logOut disconnecting the source auth key as CancelledError.
            # Do not cancel the whole batch here; the new-session final authorization check remains the safety gate.
            logger.info("Refresh source session logout cancelled by Telethon and treated as disconnected | account_id=%s", account_id)
            return
        except Exception as exc:
            if self._is_disconnected_operation_error(exc):
                # auth.logOut can close the current MTProto connection before
                # Telethon receives a clean response. Continue to the final
                # new-session/device check; if the source is still alive, that
                # check will reject the account.
                logger.info(
                    "Refresh source session logout disconnected source and will be verified by final check | account_id=%s | error=%s",
                    account_id,
                    exc.__class__.__name__,
                )
                return
            logger.warning("Refresh source session logout failed | account_id=%s | error=%s", account_id, exc.__class__.__name__)
            raise RuntimeError("Could not terminate the source session; refreshed archive was not accepted.") from exc

    async def _destroy_source_auth_key_after_success(self, old_client: TelegramClient, account_id: int) -> bool:
        """QR-only cleanup: destroy the source auth key without auth.logOut."""
        try:
            await self._action_pacer.wait_turn("source_destroy_auth_key_after_success")
            await self._ensure_connected(old_client, "source_destroy_auth_key_after_success")
            logger.info("Refresh source auth key destroy started | account_id=%s | client=%s", account_id, old_client.__class__.__name__)
            result = await asyncio.wait_for(old_client(DestroyAuthKeyRequest()), timeout=20)
            result_name = result.__class__.__name__
            logger.info("Refresh source auth key destroyed after success | account_id=%s | result=%s", account_id, result_name)
            if "fail" in result_name.casefold():
                raise RuntimeError("Telegram returned DestroyAuthKeyFail for source session.")
            return True
        except (AuthKeyNotFound, asyncio.IncompleteReadError, ConnectionError) as exc:
            # destroy_auth_key is a low-level MTProto service call. A successful
            # destroy normally makes this very connection unusable; with Telethon
            # that can surface as AuthKeyNotFound or as an abrupt 0-byte read.
            # Continue to the new-session/final-authorization checks, which are
            # the real safety gate.
            logger.info(
                "Refresh source auth key destroy disconnected source | account_id=%s | result=%s",
                account_id,
                exc.__class__.__name__,
            )
            return True
        except Exception as exc:
            logger.warning("Refresh source auth key destroy failed | account_id=%s | error=%s", account_id, exc.__class__.__name__)
            raise RuntimeError("Could not destroy the source auth key; refreshed archive was not accepted.") from exc

    async def _verify_source_session_invalidated(
        self,
        source_session_path: str,
        source_api_id: int,
        source_api_hash: str,
        source_device_profile: dict,
        account_id: int,
    ) -> bool:
        verify_client = None
        try:
            verify_client = self._build_client(
                source_session_path,
                source_device_profile,
                api_id=source_api_id,
                api_hash=source_api_hash,
            )
            await self._action_pacer.wait_turn("source_destroy_verify_reopen")
            await asyncio.wait_for(verify_client.connect(), timeout=12)
            authorized = await asyncio.wait_for(verify_client.is_user_authorized(), timeout=8)
            if authorized:
                logger.warning("Refresh source session still authorized after destroy | account_id=%s", account_id)
                return False
            logger.info("Refresh source session verified invalidated after destroy | account_id=%s", account_id)
            return True
        except (AuthKeyNotFound, asyncio.IncompleteReadError, ConnectionError) as exc:
            self._drain_client_disconnected_exception(verify_client)
            logger.info(
                "Refresh source session invalidated after destroy | account_id=%s | result=%s",
                account_id,
                exc.__class__.__name__,
            )
            return True
        except Exception as exc:
            logger.warning("Refresh source session invalidation verify failed | account_id=%s | error=%s", account_id, exc.__class__.__name__)
            return False
        finally:
            if verify_client is not None:
                with suppress(Exception):
                    await verify_client.disconnect()


    @staticmethod
    def _drain_client_disconnected_exception(client: TelegramClient | None) -> None:
        if client is None:
            return
        disconnected = getattr(client, "disconnected", None)
        if disconnected is None or not hasattr(disconnected, "done") or not disconnected.done():
            return
        with suppress(Exception):
            disconnected.result()
    async def _verify_final_authorizations(
        self,
        new_client: TelegramClient,
        account_id: int,
        *,
        source_auth_destroyed: bool = False,
        source_session_invalidated: bool = False,
        source_authorizations_clean: bool = False,
    ) -> None:
        """Require the refreshed session to be the account's only authorization."""
        attempts = 6 if self.reauth_method == "qr" else 1
        for attempt in range(1, attempts + 1):
            await self._action_pacer.wait_turn(f"final_authorizations_verify_{attempt}")

            logger.info("Refresh final authorizations check started | account_id=%s | attempt=%s/%s", account_id, attempt, attempts)
            try:
                result = await self._safe_read_call(new_client, f"final_authorizations_verify_{attempt}", account_id, lambda: new_client(GetAuthorizationsRequest()), timeout=8)
            except asyncio.TimeoutError:
                logger.warning("Refresh final authorizations check timed out | account_id=%s | attempt=%s | timeout=8", account_id, attempt)
                if attempt >= attempts:
                    await self._verify_new_session_alive_after_final_timeout(new_client, account_id)
                    return
                await asyncio.sleep(3)
                continue
            except asyncio.CancelledError as exc:
                logger.warning("Refresh final authorizations check cancelled | account_id=%s", account_id)
                raise RuntimeError(
                    "QR-переавторизация дошла до финальной проверки, но Telegram/Telethon отменил запрос после выхода старой сессии. Аккаунт не принят."
                ) from exc
            except RPCError as exc:
                logger.warning(
                    "Refresh final authorizations check RPC failed | account_id=%s | error=%s",
                    account_id,
                    exc.__class__.__name__,
                )
                raw = f"{exc.__class__.__name__} {exc}".casefold()
                if "authkeyunregistered" in raw or "key is not registered" in raw:
                    raise RuntimeError(
                        "QR-переавторизация создала новую сессию, но после очистки старой Telegram сделал новую сессию недействительной. Аккаунт не принят."
                    ) from exc
                raise

            authorizations = list(getattr(result, "authorizations", []) or [])
            current = [authorization for authorization in authorizations if getattr(authorization, "current", False)]
            for index, authorization in enumerate(authorizations, 1):
                logger.info(
                    "Refresh final authorization item | account_id=%s | attempt=%s | index=%s | current=%s | hash=%s | device=%s | app=%s | platform=%s | system=%s | date_active=%s | date_created=%s | ip=%s | country=%s",
                    account_id,
                    attempt,
                    index,
                    bool(getattr(authorization, "current", False)),
                    getattr(authorization, "hash", None) or "-",
                    getattr(authorization, "device_model", None) or "-",
                    getattr(authorization, "app_name", None) or "-",
                    getattr(authorization, "platform", None) or "-",
                    getattr(authorization, "system_version", None) or "-",
                    getattr(authorization, "date_active", None) or "-",
                    getattr(authorization, "date_created", None) or "-",
                    getattr(authorization, "ip", None) or "-",
                    getattr(authorization, "country", None) or "-",
                )
            if len(authorizations) == 1 and len(current) == 1:
                logger.info("Refresh final authorizations verified | account_id=%s | attempt=%s", account_id, attempt)
                return
            non_current = [authorization for authorization in authorizations if not getattr(authorization, "current", False)]
            destroyed_source_ghost_only = (
                self.reauth_method == "qr"
                and source_authorizations_clean
                and source_auth_destroyed
                and source_session_invalidated
                and len(current) == 1
                and bool(non_current)
                and len(authorizations) == len(non_current) + 1
            )
            if destroyed_source_ghost_only:
                logger.info(
                    "Refresh final authorizations accepted with verified destroyed source ghost | account_id=%s | attempt=%s | total=%s | ghosts=%s",
                    account_id,
                    attempt,
                    len(authorizations),
                    len(non_current),
                )
                return
            logger.warning(
                "Refresh final authorizations are not clean | account_id=%s | attempt=%s/%s | total=%s | current=%s",
                account_id,
                attempt,
                attempts,
                len(authorizations),
                len(current),
            )
            if attempt < attempts:
                await asyncio.sleep(3)
                continue
            raise RuntimeError("Final authorization check failed: the account still has extra devices.")
    async def _verify_new_session_alive_after_final_timeout(self, new_client: TelegramClient, account_id: int) -> None:
        """Do not hang forever after source logout if Telegram stalls on auth list."""
        try:

            authorized = await self._safe_read_call(new_client, "final_timeout_alive_authorized", account_id, lambda: new_client.is_user_authorized(), timeout=10)
            if not authorized:
                raise RuntimeError("new session is not authorized")
            me = await self._safe_read_call(new_client, "final_timeout_alive_get_me", account_id, lambda: new_client.get_me(), timeout=10)
        except Exception as exc:
            logger.warning(
                "Refresh final fallback alive check failed | account_id=%s | error=%s",
                account_id,
                exc.__class__.__name__,
            )
            raise RuntimeError("Final authorization check timed out and the new session could not be verified alive.") from exc
        if int(getattr(me, "id", 0) or 0) != int(account_id):
            raise RuntimeError("Final authorization fallback returned a different account.")
        logger.info(
            "Refresh final authorizations timeout accepted by alive fallback | account_id=%s",
            account_id,
        )


    async def _request_and_receive_code(self, old_client: TelegramClient, new_client: TelegramClient, phone: str, timeout: int = 120) -> tuple[str, str]:
        logger.info("Refresh login code requested | phone=%s | timeout=%s", self._mask_phone(phone), timeout)
        code_event = asyncio.Event()
        code: str | None = None
        request_started_at = datetime.now(timezone.utc)
        phone_code_hash = ""
        baseline_message_id = 0


        def is_fresh_message(message) -> bool:
            message_id = int(getattr(message, "id", 0) or 0)
            if baseline_message_id and message_id > baseline_message_id:
                return True
            message_date = getattr(message, "date", None)
            if not isinstance(message_date, datetime):
                return True
            if message_date.tzinfo is None:
                message_date = message_date.replace(tzinfo=timezone.utc)
            freshness_floor = request_started_at.replace(microsecond=0) - timedelta(seconds=3)
            return message_date >= freshness_floor

        async def load_baseline_message_id() -> int:
            try:
                messages = await asyncio.wait_for(old_client.get_messages(CODE_SENDER_ID, limit=1), timeout=LOGIN_RPC_TIMEOUT_SECONDS)
            except Exception as exc:
                logger.info("Refresh code baseline poll failed | phone=%s | error=%s", self._mask_phone(phone), exc.__class__.__name__)
                return 0
            for message in messages:
                return int(getattr(message, "id", 0) or 0)
            return 0

        async def poll_recent_code() -> str | None:
            try:
                messages = await asyncio.wait_for(old_client.get_messages(CODE_SENDER_ID, limit=12), timeout=LOGIN_RPC_TIMEOUT_SECONDS)
            except Exception as exc:
                logger.info("Refresh code poll failed | phone=%s | error=%s", self._mask_phone(phone), exc.__class__.__name__)
                return None
            for message in messages:
                if not is_fresh_message(message):
                    continue
                found = _extract_login_code(getattr(message, "raw_text", "") or getattr(message, "message", ""))
                if found:
                    return found
            return None

        async def receive_code(event):
            nonlocal code
            if event.sender_id != CODE_SENDER_ID:
                return
            if not is_fresh_message(event.message):
                logger.info("Refresh ignored stale login code message | phone=%s", self._mask_phone(phone))
                return
            found = _extract_login_code(event.raw_text)
            if found:
                code = found
                code_event.set()

        old_client.add_event_handler(receive_code, events.NewMessage(incoming=True))
        try:
            await self._action_pacer.wait_turn("send_login_code")
            await self._ensure_connected(old_client, "code_receiver")
            await self._ensure_connected(new_client, "send_login_code")
            baseline_message_id = await load_baseline_message_id()
            request_started_at = datetime.now(timezone.utc)
            sent_code = await asyncio.wait_for(new_client.send_code_request(phone), timeout=LOGIN_RPC_TIMEOUT_SECONDS)
            phone_code_hash = str(getattr(sent_code, "phone_code_hash", "") or "")
            if not phone_code_hash:
                logger.info("Refresh login code hash missing from send_code_request | phone=%s", self._mask_phone(phone))
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                try:
                    await asyncio.wait_for(code_event.wait(), timeout=min(1.0, remaining))
                except asyncio.TimeoutError:
                    polled_code = await poll_recent_code()
                    if polled_code:
                        code = polled_code
                        code_event.set()
                if code_event.is_set():
                    break
            if not code:
                raise RuntimeError(f"Код входа не поступил в старую сессию за {timeout} секунд")
            if not phone_code_hash:
                raise RuntimeError("\u041d\u0435 \u0443\u0434\u0430\u043b\u043e\u0441\u044c \u043f\u043e\u043b\u0443\u0447\u0438\u0442\u044c phone_code_hash \u0434\u043b\u044f \u0432\u0445\u043e\u0434\u0430")
            return code, phone_code_hash
        finally:
            old_client.remove_event_handler(receive_code)


    async def _ensure_connected(self, client: TelegramClient, label: str) -> None:
        try:
            if client.is_connected():
                return
        except Exception:
            pass
        last_exc: Exception | None = None
        for attempt in range(1, TRANSIENT_OPERATION_MAX_ATTEMPTS + 1):
            try:
                logger.info(
                    "Refresh reconnecting Telegram client | label=%s | attempt=%s/%s",
                    label,
                    attempt,
                    TRANSIENT_OPERATION_MAX_ATTEMPTS,
                )
                await self._action_pacer.pause(f"reconnect_{label}_{attempt}", minimum=0.25, jitter=0.15)
                await asyncio.wait_for(client.connect(), timeout=15)
                if not client.is_connected():
                    raise RuntimeError(f"Telegram client is still disconnected after reconnect: {label}")
                return
            except Exception as exc:
                last_exc = exc
                raw = f"{exc.__class__.__name__} {exc}".casefold()
                retryable = self._is_deferred_batch_retry_error(exc) or "still disconnected" in raw or "could not verify" in raw
                if attempt >= TRANSIENT_OPERATION_MAX_ATTEMPTS or not retryable:
                    raise RuntimeError(f"Could not reconnect Telegram client: {label}") from exc
                with suppress(Exception):
                    await client.disconnect()
                await asyncio.sleep(min(2.0, TRANSIENT_RETRY_BASE_DELAY_SECONDS * attempt))
        raise RuntimeError(f"Could not reconnect Telegram client: {label}") from last_exc

    @staticmethod
    def _authorization_timestamp(authorization) -> int:
        values = []
        for field in ("date_active", "date_created"):
            value = getattr(authorization, field, None)
            if isinstance(value, datetime):
                values.append(int(value.timestamp()))
            elif isinstance(value, (int, float)):
                values.append(int(value))
        return max(values) if values else 0

    @staticmethod
    def _mask_phone(value: object) -> str:
        digits = "".join(ch for ch in str(value or "") if ch.isdigit())
        if len(digits) <= 4:
            return str(value or "-")
        return f"+***{digits[-4:]}"

    def _new_session_path(self, account_id: int) -> str:
        descriptor, path = tempfile.mkstemp(prefix=f"new_{account_id}_", suffix=".session", dir=self.output_dir)
        os.close(descriptor)
        return path

    def _result_metadata(self, account: dict, session_file_name: str) -> dict:
        return {
            "app_id": int(self.api_id),
            "app_hash": str(self.api_hash),
            "device": str(account.get("device") or "Desktop"),
            "sdk": str(account.get("sdk") or "Windows 11"),
            "app_version": str(account.get("app_version") or "7.3.5 x64"),
            "lang_code": "en",
            "system_lang_code": "en-US",
            "lang_pack": "tdesktop",
            "phone": account.get("phone") or None,
            "user_id": int(account.get("user_id") or 0),
            "username": account.get("username") or None,
            "first_name": account.get("first_name") or None,
            "last_name": account.get("last_name") or None,
            **({"twoFA": account.get("twoFA") or account.get("twofa_password")} if (account.get("twoFA") or account.get("twofa_password")) else {}),
            "session_file": session_file_name,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }

    @staticmethod
    def _unique_arcname(arcname: str, used: set[str], label: str) -> str:
        candidate = PurePosixPath(str(arcname)).name or "account"
        if candidate not in used:
            used.add(candidate)
            return candidate
        stem = Path(candidate).stem or "account"
        suffix = Path(candidate).suffix
        safe_label = re.sub(r"[^A-Za-z0-9._-]+", "_", str(label))[:48] or "account"
        counter = 2
        while True:
            candidate = f"{safe_label}_{counter}_{stem}{suffix}"
            if candidate not in used:
                used.add(candidate)
                return candidate
            counter += 1

    def _write_result_json(self, json_path: str, account: dict, session_file_name: str) -> None:
        with open(json_path, "w", encoding="utf-8") as json_file:
            json.dump(self._result_metadata(account, session_file_name), json_file, ensure_ascii=False, indent=2)
            json_file.write("\n")

    def _create_result_archive(self, session_path: str, json_path: str, *, account: dict, session_arcname: str | None = None, json_arcname: str | None = None) -> str:
        descriptor, archive_path = tempfile.mkstemp(prefix="refreshed_", suffix=".zip", dir=self.output_dir)
        os.close(descriptor)
        stem = os.path.splitext(os.path.basename(session_path))[0]
        session_arcname = session_arcname or f"{stem}.session"
        json_arcname = json_arcname or f"{Path(session_arcname).stem}.json"
        self._write_result_json(json_path, account, session_arcname)
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(session_path, arcname=session_arcname)
            archive.write(json_path, arcname=json_arcname)
        return archive_path

    @staticmethod
    def delete_session_files(session_path: str) -> None:
        for path in (session_path, f"{session_path}-journal", f"{session_path}-wal", f"{session_path}-shm"):
            for attempt in range(1, 6):
                try:
                    os.remove(path)
                    break
                except FileNotFoundError:
                    break
                except PermissionError:
                    if attempt >= 5:
                        logger.warning("Could not delete locked session file | path=%s", path)
                        break
                    time.sleep(0.2 * attempt)
