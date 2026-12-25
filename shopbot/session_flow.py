from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import re
import shutil
import sqlite3
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from telethon import functions, types
from telethon.errors import (
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    PhoneNumberBannedError,
    PhoneNumberFloodError,
    PhoneNumberInvalidError,
    SessionPasswordNeededError,
)
from telethon.tl.functions.account import GetAuthorizationsRequest, ResetAuthorizationRequest

from .config import Settings
from .db import get_product_session_path, update_code_fetched_at, get_product, update_product_session_path
from .paths import product_session_base_path, temp_session_base_path
from .proxy_store import load_global_proxy, load_workout_proxy
from .proxy_utils import build_telegram_client, format_proxy_summary
from .session_metadata import copy_session_metadata, ensure_telethon_compatible_session_file, load_session_metadata, write_session_metadata
from .resell.pacing import TelegramActionPacer
from .session_guard import session_guard

logger = logging.getLogger(__name__)
LOGIN_STEP_TIMEOUT = 25
VERIFICATION_ATTEMPTS = 2
_DEFAULT_PROXY_SETTINGS = object()

_VERIFICATION_CODE_RE = re.compile(r"(?<!\d)(\d(?:[\d\s\-\u2010-\u2015\u2212\u200b\u200c\u200d]{2,18}\d)?)(?!\d)")
_VERIFICATION_CODE_CONTEXT_RE = re.compile(r"\b(code|otp|passcode|login|log\s*in|sign\s*in|telegram|парол|код|подтверж|вход|войти|телеграм)\b", re.IGNORECASE)
_VERIFICATION_DIALOG_KEYS = {
    "verificationcodes",
}


def _dialog_name_key(value: str | None) -> str:
    return re.sub(r"[\W_]+", "", value or "", flags=re.UNICODE).casefold()


def _entity_key(entity) -> tuple[str, object]:
    return type(entity).__name__, getattr(entity, "id", repr(entity))


def _ascii_digits(value: str) -> str:
    digits: list[str] = []
    for char in value or "":
        try:
            digits.append(str(unicodedata.decimal(char)))
        except (TypeError, ValueError):
            pass
    return "".join(digits)


def _extract_verification_codes(text: str, *, require_context: bool = True, min_length: int = 4, max_length: int = 8) -> list[str]:
    candidates: list[str] = []
    for match in _VERIFICATION_CODE_RE.finditer(text or ""):
        code = _ascii_digits(match.group(1))
        if min_length <= len(code) <= max_length:
            candidates.append(code)
    if not candidates:
        return []
    if require_context and not _VERIFICATION_CODE_CONTEXT_RE.search(text or ""):
        return []
    return candidates

def _mask_code(code: str) -> str:
    text = str(code or "")
    if len(text) <= 2:
        return "***"
    return f"{text[0]}***{text[-1]}"


def _mask_digits_in_text(text: str, *, limit: int = 120) -> str:
    preview = (text or "").replace("\n", " ").strip()[:limit]
    return re.sub(r"\b\d{4,8}\b", "***", preview)


@dataclass(slots=True)
class ActiveLogin:
    login_id: str
    phone: str
    temp_session_base: Path
    client: object
    phone_code_hash: str
    proxy_settings: dict | None = None
    password_used: str = ""
    metadata: dict | None = None
    pacer: TelegramActionPacer | None = None


class LoginExpiredError(RuntimeError):
    pass


_FROZEN_RPC_MARKERS = (
    "FROZEN_METHOD_INVALID",
    "FROZEN_PARTICIPANT_MISSING",
)


def _decode_telegram_json(value):
    """Convert Telethon's JSON TL objects into regular Python values."""
    if isinstance(value, types.JsonObject):
        return {item.key: _decode_telegram_json(item.value) for item in value.value}
    if isinstance(value, types.JsonArray):
        return [_decode_telegram_json(item) for item in value.value]
    if isinstance(value, (types.JsonString, types.JsonNumber, types.JsonBool)):
        return value.value
    if isinstance(value, types.JsonNull):
        return None
    return value


def _is_frozen_rpc_error(exc: Exception) -> bool:
    details = " ".join(
        part for part in (str(getattr(exc, "message", "") or ""), str(exc), type(exc).__name__) if part
    ).upper()
    compact_details = re.sub(r"[^A-Z]", "", details)
    compact_markers = tuple(marker.replace("_", "") for marker in _FROZEN_RPC_MARKERS)
    return any(marker in details for marker in _FROZEN_RPC_MARKERS) or any(
        marker in compact_details for marker in compact_markers
    )



def format_freeze_error(result: dict) -> str:
    """Use Telegram's freeze timestamp, never the time our checker detected it."""
    raw = result.get('freeze_since')
    try:
        stamp = float(raw)
        if stamp <= 0:
            raise ValueError('Missing timestamp')
        date = datetime.fromtimestamp(stamp, timezone(timedelta(hours=5))).strftime('%d.%m.%Y %H:%M:%S')
        date += ' (UTC+5)'
    except (TypeError, ValueError, OverflowError, OSError):
        date = 'Telegram не сообщил дату'
    return 'Аккаунт заморожен Telegram.\nДата заморозки: ' + date


class ShopSessionManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.active: dict[int, ActiveLogin] = {}
        self._connection_slots = asyncio.Semaphore(5)

    @contextlib.asynccontextmanager
    async def _get_session_lock(self, session_path: str | Path):
        async with session_guard(session_path):
            async with self._connection_slots:
                yield

    async def cleanup(self, admin_id: int) -> None:
        flow = self.active.pop(admin_id, None)
        if not flow:
            return
        try:
            await flow.client.disconnect()
        except Exception:
            pass
        for suffix in (".session", ".json", ".original.json", ".session-journal", ".session-wal", ".session-shm"):
            path = Path(f"{flow.temp_session_base}{suffix}")
            if path.exists():
                try:
                    path.unlink()
                except Exception:
                    pass

    def _cleanup_temp_files(self, temp_session_base: Path) -> None:
        for suffix in (".session", ".json", ".original.json", ".session-journal", ".session-wal", ".session-shm"):
            path = Path(f"{temp_session_base}{suffix}")
            if path.exists():
                try:
                    path.unlink()
                except Exception:
                    logger.warning("Could not remove temp session file: %s", path)

    def _load_client_metadata(self, session_base: Path, fallback: dict | None = None) -> dict:
        if fallback:
            return fallback
        return load_session_metadata(
            session_base,
            default_api_id=self.settings.api_id,
            default_api_hash=self.settings.api_hash,
        )

    def _build_client(self, session_base: Path, proxy_settings: dict | None, metadata: dict | None = None):
        profile = self._load_client_metadata(session_base, metadata)
        return build_telegram_client(
            session_base,
            int(profile.get("api_id") or self.settings.api_id),
            str(profile.get("api_hash") or self.settings.api_hash),
            proxy_settings,
            device_model=str(profile["device_model"]),
            system_version=str(profile["system_version"]),
            app_version=str(profile["app_version"]),
            lang_code=str(profile["lang_code"]),
            system_lang_code=str(profile["system_lang_code"]),
            receive_updates=False,
            request_retries=0,
            connection_retries=0,
            flood_sleep_threshold=0,
        )

    async def _get_product_session_path(self, product_id: int) -> str | None:
        session_path = get_product_session_path(product_id)
        if inspect.isawaitable(session_path):
            session_path = await session_path
        return session_path

    async def logout_and_delete_product_session(self, product_id: int) -> bool:
        session_path = await self._get_product_session_path(product_id)
        if not session_path:
            return False

        removed_any = await self.logout_and_delete_session_path(
            session_path,
            label=f"product={product_id}",
        )
        await update_product_session_path(product_id, "")
        return removed_any

    async def logout_and_delete_session_path(self, session_path: str | Path, *, label: str = "session") -> bool:
        """Log out and remove exactly one server-side session file.

        Unlike ``terminate_other_sessions_from_path``, this never calls
        authorization-reset methods and therefore cannot affect other sessions.
        """
        if not session_path:
            return False

        session_file = Path(session_path)
        if not session_file.exists():
            return False

        proxy_settings = load_global_proxy()
        last_error: Exception | None = None
        logged_out = False

        async with self._get_session_lock(session_file):
            session_file = ensure_telethon_compatible_session_file(session_file)
            metadata = self._load_client_metadata(session_file)
            for attempt in range(1, 4):
                client = None
                try:
                    client = self._build_client(session_file, proxy_settings, metadata)
                    await self._connect_with_backoff(client, max_retries=3)
                    if not await self._run_once(client.is_user_authorized(), timeout=12):
                        logged_out = True
                        logger.info("Session was already unauthorized | %s", label)
                        break
                    await asyncio.wait_for(client.log_out(), timeout=25)
                    logged_out = True
                    logger.info("Session logged out | %s | attempt=%s", label, attempt)
                    break
                except Exception as exc:
                    error_text = f"{type(exc).__name__}: {exc}"
                    if "AUTH_KEY_UNREGISTERED" in error_text or "SESSION_REVOKED" in error_text:
                        logged_out = True
                        logger.info(
                            "Session was already invalid while terminating | %s | attempt=%s | error=%s",
                            label,
                            attempt,
                            error_text,
                        )
                        break
                    last_error = exc
                    logger.warning(
                        "Could not logout session, retrying | %s | attempt=%s/3 | error=%s",
                        label,
                        attempt,
                        error_text,
                    )
                finally:
                    if client:
                        with contextlib.suppress(Exception):
                            await client.disconnect()
                if attempt < 3:
                    await asyncio.sleep(0.8 * attempt)

            if not logged_out:
                logger.error(
                    "Could not logout session | %s",
                    label,
                    exc_info=(type(last_error), last_error, last_error.__traceback__) if last_error else False,
                )
                if last_error:
                    raise last_error
                raise RuntimeError("Не удалось завершить сессию")

            removed_any = False
            candidates = {session_file}
            base_text = str(session_file)
            if base_text.endswith(".session"):
                base_text = base_text[:-8]
            for suffix in (".session", ".json", ".original.json", ".session-journal", ".session-wal", ".session-shm"):
                candidates.add(Path(f"{base_text}{suffix}"))
            for path in candidates:
                if path.exists():
                    try:
                        path.unlink()
                        removed_any = True
                    except Exception:
                        logger.warning("Could not remove session file | %s | path=%s", label, path)

            return removed_any
    async def _get_code_dialogs(self, client, *, source: str = "telegram") -> list:
        if source != "verification":
            async for dialog in client.iter_dialogs():
                entity = dialog.entity
                entity_id = getattr(entity, "id", None)
                entity_username = (getattr(entity, "username", None) or "").lower()
                if entity_id == 777000 or entity_username == "telegram":
                    return [dialog]
            return [await client.get_entity(777000)]

        entities = []
        seen = set()

        def add_entity(entity) -> None:
            key = _entity_key(entity)
            if key in seen:
                return
            seen.add(key)
            entities.append(entity)

        for peer in ("VerificationCodes", "@VerificationCodes", 489000):
            try:
                add_entity(await client.get_entity(peer))
            except Exception:
                logger.debug("Verification code entity not available | peer=%s", peer, exc_info=True)

        try:
            async for dialog in client.iter_dialogs(limit=100):
                entity = dialog.entity
                entity_id = getattr(entity, "id", None)
                names = {
                    _dialog_name_key(getattr(dialog, "name", None)),
                    _dialog_name_key(getattr(entity, "title", None)),
                    _dialog_name_key(getattr(entity, "first_name", None)),
                    _dialog_name_key(getattr(entity, "username", None)),
                }
                if entity_id == 489000 or names & _VERIFICATION_DIALOG_KEYS:
                    add_entity(entity)
        except Exception:
            logger.debug("Verification code dialog scan failed", exc_info=True)

        return entities

    async def _get_telegram_dialog(self, client):
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            entity_id = getattr(entity, "id", None)
            entity_username = (getattr(entity, "username", None) or "").lower()
            if entity_id == 777000 or entity_username == "telegram":
                return dialog
        return await client.get_entity(777000)
    def _looks_like_new_login_notice(self, text: str) -> bool:
        normalized = (text or "").casefold()
        if not normalized:
            logger.debug("Login notice check skipped: empty text")
            return False
        
        # Отфильтровываем ТОЛЬКО явные сообщения о коде подтверждения
        code_only_markers = ("login code is:", "к0d для входа:", "к0d входа:", "your login code")
        for marker in code_only_markers:
            if marker in normalized:
                logger.debug("Login notice check skipped: login-code marker matched | marker=%s", marker)
                return False
        
        login_markers = (
            # Английские маркеры
            "new login",
            "login from",
            "login into",
            "logged in",
            "new device",
            "new session",
            "successful login",
            "login confirmed",
            "new location",
            "unknown location",
            # Русские маркеры
            "новый вход",
            "вход в Telegram",
            "вход с нового",
            "обнаружили вход",
            "новая сессия",
            "новое устройство",
            "выполнен вход",
            "вход выполнен",
            "вы вошли",
            "успешно вошли",
            "вход успешен",
            "вход с неизвестного",
            "вход из неизвестной",
            "подтвердили вход",
            "вход подтвержден",
        )
        
        for marker in login_markers:
            if marker in normalized:
                logger.info("Login notice marker matched | marker=%s", marker)
                return True
        
        logger.debug("Login notice check missed | text=%s", _mask_digits_in_text(text, limit=80))
        return False

    async def _connect_with_backoff(self, client, max_retries: int = 6, base_delay: float = 0.6) -> None:
        # Verification/login owns the retry budget; do not multiply retries here.
        max_retries = 1
        for attempt in range(max_retries):
            try:
                await asyncio.wait_for(client.connect(), timeout=LOGIN_STEP_TIMEOUT)
                if not client.is_connected():
                    raise ConnectionError("Telethon не установил соединение.")
                return
            except (ValueError, OSError, ConnectionError, EOFError, asyncio.IncompleteReadError, asyncio.TimeoutError, sqlite3.OperationalError) as e:
                if isinstance(e, sqlite3.OperationalError) and "database is locked" not in str(e).casefold():
                    raise
                if attempt == max_retries - 1:
                    raise
                logger.warning("Telegram connect failed on attempt %s/%s: %s", attempt + 1, max_retries, e)
                delay = base_delay * (2 ** attempt)
                await asyncio.sleep(delay)

    async def _run_once(self, awaitable, *, timeout: int = LOGIN_STEP_TIMEOUT):
        return await asyncio.wait_for(awaitable, timeout=timeout)

    @staticmethod
    def _is_retryable_verification_result(result: dict | None) -> bool:
        if not result or result.get("alive") or result.get("fatal"):
            return False
        raw = f"{result.get('error', '')} {result.get('error_type', '')}".casefold()
        hard_fail_markers = (
            "not authorized",
            "unauthor",
            "authkey",
            "auth key",
            "session revoked",
            "user deactivated",
            "database disk image is malformed",
            "file is not a database",
            "malformed",
            "password",
            "checkpassword",
            "2fa",
            "frozen",
            "flood",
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
            "proxy",
            "database is locked",
            "rpc_call_fail",
        )
        return any(marker in raw for marker in retryable_markers)

    def _format_login_error(self, exc: Exception, proxy_settings: dict | None = None) -> str:
        if isinstance(exc, PhoneNumberBannedError):
            return "Номер забанен/заморожен Telegram и не может войти через API."
        if isinstance(exc, PhoneNumberInvalidError):
            return "Telegram считает номер некорректным."
        if isinstance(exc, PhoneNumberFloodError):
            return "Слишком много попыток входа по этому номеру. Нужно подождать."
        if isinstance(exc, FloodWaitError):
            return f"Telegram просит подождать {exc.seconds} сек. перед новой попыткой."
        if isinstance(exc, PhoneCodeExpiredError):
            return "Код уже истёк. Начни добавление заново."
        if isinstance(exc, PasswordHashInvalidError):
            return "Неверный пароль 2FA."

        details = str(exc).strip() or type(exc).__name__
        if proxy_settings:
            return (
                "Не удалось выполнить вход через заданный прокси.\n\n"
                f"{format_proxy_summary(proxy_settings)}\n\n"
                f"Ошибка: {details}"
            )
        return details

    async def send_code(self, admin_id: int, phone: str, proxy_settings=_DEFAULT_PROXY_SETTINGS) -> None:
        await self.cleanup(admin_id)
        login_id = str(int(time.time() * 1000))
        temp_base = temp_session_base_path(admin_id, login_id)
        if proxy_settings is _DEFAULT_PROXY_SETTINGS:
            proxy_settings = load_global_proxy()
        elif proxy_settings:
            proxy_settings = dict(proxy_settings)
        else:
            proxy_settings = None
        login_metadata = write_session_metadata(
            temp_base,
            {},
            default_api_id=self.settings.api_id,
            default_api_hash=self.settings.api_hash,
            extra={"phone": phone},
        )
        _ = login_metadata

        client = None
        try:
            metadata = self._load_client_metadata(temp_base)
            client = self._build_client(temp_base, proxy_settings, metadata)
            pacer = TelegramActionPacer(minimum_interval_seconds=1.0, jitter_seconds=0.8)
            await self._connect_with_backoff(client, max_retries=6)
            await pacer.wait_turn("login_send_code")
            sent = await self._run_once(client.send_code_request(phone))
        except (RuntimeError, ValueError, OSError, ConnectionError, EOFError, asyncio.IncompleteReadError, asyncio.TimeoutError) as e:
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:
                    pass
            self._cleanup_temp_files(temp_base)
            if proxy_settings:
                logger.warning("Ошибка подключения через заданный прокси: %s", e)
                raise RuntimeError(self._format_login_error(e, proxy_settings)) from e
            raise
        except Exception as e:
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:
                    pass
            self._cleanup_temp_files(temp_base)
            raise RuntimeError(self._format_login_error(e, proxy_settings)) from e

        self.active[admin_id] = ActiveLogin(
            login_id=login_id,
            phone=phone,
            temp_session_base=temp_base,
            client=client,
            phone_code_hash=sent.phone_code_hash,
            proxy_settings=proxy_settings,
            metadata=self._load_client_metadata(temp_base),
            pacer=pacer,
        )

    def get(self, admin_id: int) -> ActiveLogin:
        flow = self.active.get(admin_id)
        if not flow:
            raise LoginExpiredError("Сессия логина истекла. Начни добавление заново.")
        return flow

    async def submit_code(self, admin_id: int, code: str):
        flow = self.get(admin_id)
        try:
            async def sign_in():
                if flow.pacer:
                    await flow.pacer.wait_turn("login_sign_in")
                await flow.client.sign_in(phone=flow.phone, code=code, phone_code_hash=flow.phone_code_hash)
                if flow.pacer:
                    await flow.pacer.wait_turn("login_get_me")
                me = await flow.client.get_me()
                return me
            
            me = await self._run_once(sign_in())
            return {"ok": True, "need_password": False, "me": me}
        except SessionPasswordNeededError:
            return {"ok": True, "need_password": True, "me": None}
        except PhoneCodeInvalidError:
            return {"ok": False, "reason": "invalid_code"}
        except Exception as exc:
            raise RuntimeError(self._format_login_error(exc, flow.proxy_settings)) from exc

    async def submit_password(self, admin_id: int, password: str):
        flow = self.get(admin_id)
        
        async def sign_with_password():
            if flow.pacer:
                await flow.pacer.wait_turn("login_2fa_sign_in")
            await flow.client.sign_in(password=password)
            if flow.pacer:
                await flow.pacer.wait_turn("login_2fa_get_me")
            me = await flow.client.get_me()
            return me
        
        try:
            me = await self._run_once(sign_with_password())
        except Exception as exc:
            raise RuntimeError(self._format_login_error(exc, flow.proxy_settings)) from exc
        flow.password_used = password
        flow.metadata = self._load_client_metadata(flow.temp_session_base, flow.metadata)
        flow.metadata["twofa_password"] = password
        write_session_metadata(
            flow.temp_session_base,
            flow.metadata,
            default_api_id=self.settings.api_id,
            default_api_hash=self.settings.api_hash,
            extra={"phone": flow.phone},
        )
        return me

    async def finalize_product_session(self, admin_id: int, product_id: int) -> Path:
        flow = self.get(admin_id)
        final_base = product_session_base_path(product_id)
        final_session = Path(f"{final_base}.session")
        source_session = Path(f"{flow.temp_session_base}.session")
        if not source_session.exists():
            raise RuntimeError("Файл сессии не найден после логина.")
        try:
            await flow.client.disconnect()
        except Exception:
            pass
        final_session.parent.mkdir(parents=True, exist_ok=True)
        if final_session.exists():
            final_session.unlink()
        shutil.copy2(source_session, final_session)
        copy_session_metadata(flow.temp_session_base, final_session)
        for suffix in (".session", ".json", ".original.json", ".session-journal", ".session-wal", ".session-shm"):
            path = Path(f"{flow.temp_session_base}{suffix}")
            if path.exists():
                try:
                    path.unlink()
                except Exception:
                    pass
        self.active.pop(admin_id, None)
        return final_session

    async def fetch_code_from_session_path(self, session_path: str | Path, *, label: str = "session", source: str = "telegram", use_proxy: bool = True, proxy_scope: str = "shop") -> str:
        """Fetch the newest login code from a service dialog."""
        session_file = Path(session_path) if session_path else None
        if not session_file or not session_file.exists():
            raise RuntimeError("Сессия не найдена. Обратитесь к администратору.")

        async with self._get_session_lock(session_file):
            session_file = ensure_telethon_compatible_session_file(session_file)
            proxy_settings = load_workout_proxy() if use_proxy and proxy_scope == "workout" else (load_global_proxy() if use_proxy else None)
            metadata = self._load_client_metadata(session_file)
            client = self._build_client(session_file, proxy_settings, metadata)
            since_dt = datetime.now(timezone.utc) - timedelta(minutes=5)
            messages_checked = 0
            fresh_messages = 0

            logger.info(
                "Code fetch started | label=%s | source=%s | since=%s | proxy=%s",
                label,
                source,
                since_dt.isoformat(timespec="seconds"),
                format_proxy_summary(proxy_settings) if proxy_settings else "none",
            )

            try:
                await self._connect_with_backoff(client, max_retries=6)

                if not await client.is_user_authorized():
                    raise RuntimeError("Сессия недействительна. Обратитесь к администратору.")

                if source == "verification":
                    with contextlib.suppress(Exception):
                        await client(functions.account.UpdateStatusRequest(offline=False))

                try:
                    target_dialogs = await self._get_code_dialogs(client, source=source)
                except Exception as exc:
                    logger.warning("Code fetch failed: service dialogs not found | label=%s", label)
                    raise RuntimeError("Не удалось найти служебный чат с кодами.") from exc

                if not target_dialogs:
                    raise RuntimeError("Не удалось найти служебный чат с кодами.")
                logger.info("Code fetch dialogs ready | label=%s | source=%s | count=%s", label, source, len(target_dialogs))
                found_codes: list[tuple[datetime, str]] = []
                max_poll_attempts = 3 if source == "verification" else 1
                poll_attempt = 0
                while True:
                    poll_attempt += 1
                    if source == "verification":
                        with contextlib.suppress(Exception):
                            await client.get_me()

                    for dialog in target_dialogs:
                        entity = getattr(dialog, "entity", dialog)
                        dialog_id = getattr(entity, "id", "-")
                        dialog_name = getattr(dialog, "name", None) or getattr(entity, "title", None) or getattr(entity, "username", None) or "-"
                        if source == "verification":
                            with contextlib.suppress(Exception):
                                preview = await client.get_messages(dialog, limit=1)
                                if preview:
                                    await client.send_read_acknowledge(dialog, message=preview[0])
                        async for msg in client.iter_messages(dialog, limit=20):
                            messages_checked += 1
                            msg_date = msg.date.astimezone(timezone.utc) if hasattr(msg.date, "astimezone") else msg.date
                            if msg_date.tzinfo is None:
                                msg_date = msg_date.replace(tzinfo=timezone.utc)

                            if msg_date < since_dt:
                                logger.debug(
                                    "Code fetch message skipped: old | label=%s | source=%s | attempt=%s | dialog=%s/%s | msg=%s | date=%s",
                                    label,
                                    source,
                                    poll_attempt,
                                    dialog_id,
                                    dialog_name,
                                    messages_checked,
                                    msg_date.isoformat(timespec="seconds"),
                                )
                                continue

                            fresh_messages += 1
                            text = getattr(msg, "message", None) or msg.text or ""
                            if source == "verification":
                                codes = _extract_verification_codes(text, require_context=True)
                                code = codes[0] if codes else ""
                            else:
                                codes = _extract_verification_codes(text, require_context=True, min_length=5, max_length=8)
                                code = codes[0] if codes else ""
                            if code:
                                found_codes.append((msg_date, code))
                                logger.info(
                                    "Code candidate found | label=%s | source=%s | attempt=%s | dialog=%s/%s | msg=%s | date=%s | code=%s",
                                    label,
                                    source,
                                    poll_attempt,
                                    dialog_id,
                                    dialog_name,
                                    messages_checked,
                                    msg_date.isoformat(timespec="seconds"),
                                    _mask_code(code),
                                )
                            else:
                                logger.debug(
                                    "Code fetch message checked: no code | label=%s | source=%s | attempt=%s | dialog=%s/%s | msg=%s | date=%s | text=%s",
                                    label,
                                    source,
                                    poll_attempt,
                                    dialog_id,
                                    dialog_name,
                                    messages_checked,
                                    msg_date.isoformat(timespec="seconds"),
                                    _mask_digits_in_text(text),
                                )
                    if found_codes or poll_attempt >= max_poll_attempts:
                        break
                    logger.debug(
                        "Code fetch waiting for verification message | label=%s | attempt=%s/%s | checked=%s | fresh=%s",
                        label,
                        poll_attempt,
                        max_poll_attempts,
                        messages_checked,
                        fresh_messages,
                    )
                    await asyncio.sleep(3)

                if not found_codes:
                    logger.warning(
                        "Code fetch finished without result | label=%s | checked=%s | fresh=%s | since=%s",
                        label,
                        messages_checked,
                        fresh_messages,
                        since_dt.isoformat(timespec="seconds"),
                    )
                    if source == "verification" and messages_checked == 0:
                        raise RuntimeError("В Verification Codes нет доступных сообщений с кодом. Скорее всего код реально не пришел на аккаунт.")
                    raise RuntimeError("Пока новых кодов нет.")

                found_codes.sort(key=lambda item: item[0])
                last_date, last_code = found_codes[-1]
                logger.info(
                    "Code fetch succeeded | label=%s | candidates=%s | checked=%s | selected_date=%s | code=%s",
                    label,
                    len(found_codes),
                    messages_checked,
                    last_date.isoformat(timespec="seconds"),
                    _mask_code(last_code),
                )
                return last_code

            except Exception as exc:
                logger.exception(
                    "Code fetch failed | label=%s | checked=%s | fresh=%s",
                    label,
                    messages_checked,
                    fresh_messages,
                )
                raise RuntimeError(f"Ошибка при получении кода: {str(exc)}") from exc
            finally:
                try:
                    await client.disconnect()
                except Exception:
                    logger.debug("Could not disconnect code fetch client | label=%s", label, exc_info=True)

    async def fetch_code_from_telegram(self, product_id: int) -> str:
        session_path = await self._get_product_session_path(product_id)
        code = await self.fetch_code_from_session_path(session_path or "", label=f"product:{product_id}", source="telegram")
        try:
            await update_code_fetched_at(product_id)
            logger.info("Code fetch timestamp saved | product=%s", product_id)
        except Exception:
            logger.exception("Could not save code fetch timestamp | product=%s", product_id)
        return code
    async def detect_buyer_login(self, product_id: int, since: str | None) -> dict:
        return {"confirmed": False, "error": "Auto login verification removed"}
        """Detect buyer login by checking for new active product sessions.
        
        Uses GetAuthorizationsRequest API to get sessions with creation dates,
        filters for sessions created after deal start (sold_at).
        More reliable than message text search.
        """
        session_path = await self._get_product_session_path(product_id)
        if not session_path or not Path(session_path).exists():
            return {"confirmed": False, "error": "Сессия товара не найдена"}

        proxy_settings = load_global_proxy()
        client = self._build_client(Path(session_path), proxy_settings)
        
        # Ищем входы ПОСЛЕ момента начала сделки (sold_at)
        # Используем sold_at как границу поиска - сессия должна быть создана ПОСЛЕ этого времени
        search_since_dt = self._parse_dt(since)
        logger.info(
            "Buyer login check started | product=%s | since=%s | sold_at=%s",
            product_id,
            search_since_dt.isoformat(),
            since,
        )

        try:
            await self._connect_with_backoff(client, max_retries=6)
            if not await client.is_user_authorized():
                return {"confirmed": False, "error": "Сессия товара недействительна"}

            # Get all active sessions using GetAuthorizationsRequest API
            auth_request = GetAuthorizationsRequest()
            result = await client(auth_request)
            
            sessions_total = len(result.authorizations) if hasattr(result, 'authorizations') else 0
            logger.info("Buyer login check authorizations loaded | product=%s | total=%s", product_id, sessions_total)
            
            for idx, session in enumerate(result.authorizations, 1):
                session_date = session.date_created
                
                # Ensure session_date is timezone-aware (UTC)
                if hasattr(session_date, 'astimezone'):
                    session_date = session_date.astimezone(timezone.utc)
                elif session_date.tzinfo is None:
                    session_date = session_date.replace(tzinfo=timezone.utc)
                
                device_info = getattr(session, 'device_model', 'unknown')
                app_name = getattr(session, 'app_name', 'unknown')
                
                logger.info(
                    "Buyer login check session | product=%s | index=%s | created=%s | device=%s | app=%s",
                    product_id,
                    idx,
                    session_date.isoformat(),
                    device_info,
                    app_name,
                )
                
                # Check if session was created STRICTLY AFTER deal start
                if session_date > search_since_dt:
                    logger.info(
                        "Buyer login confirmed | product=%s | index=%s | created=%s | since=%s",
                        product_id,
                        idx,
                        session_date.isoformat(),
                        search_since_dt.isoformat(),
                    )
                    return {
                        "confirmed": True,
                        "session_date": session_date.isoformat(timespec="seconds"),
                        "device": f"{device_info}",
                    }
                else:
                    logger.debug(
                        "Buyer login session skipped: old | product=%s | index=%s | created=%s | since=%s",
                        product_id,
                        idx,
                        session_date.isoformat(),
                        search_since_dt.isoformat(),
                    )
            
            logger.warning(
                "Buyer login not confirmed | product=%s | checked=%s | since=%s",
                product_id,
                sessions_total,
                search_since_dt.isoformat(),
            )
            return {"confirmed": False, "error": "Новая сессия не обнаружена"}
        except Exception as e:
            logger.exception("Buyer login check failed | product=%s", product_id)
            return {"confirmed": False, "error": str(e) or type(e).__name__}
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

    @staticmethod
    def _verification_exception_result(exc: Exception) -> dict:
        class_name = type(exc).__name__
        details = str(exc).strip() or class_name
        normalized_name = class_name.casefold()
        normalized_details = details.casefold()
        frozen = _is_frozen_rpc_error(exc)
        fatal_markers = (
            "authkeyunregistered",
            "authkeyduplicated",
            "sessionrevoked",
            "userdeactivated",
            "phonenumberbanned",
        )
        fatal_text_markers = (
            "auth key is not registered",
            "authorization key",
            "session revoked",
            "user deactivated",
            "account has been deleted",
        )
        fatal = frozen or any(marker in normalized_name for marker in fatal_markers) or any(
            marker in normalized_details for marker in fatal_text_markers
        )
        if frozen:
            error = f"\u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u0437\u0430\u043c\u043e\u0440\u043e\u0436\u0435\u043d Telegram ({class_name}): {details}"
        elif fatal:
            error = f"\u0421\u0435\u0441\u0441\u0438\u044f \u043d\u0435\u0434\u0435\u0439\u0441\u0442\u0432\u0438\u0442\u0435\u043b\u044c\u043d\u0430 ({class_name}): {details}"
        elif isinstance(exc, FloodWaitError):
            error = f"\u0412\u0440\u0435\u043c\u0435\u043d\u043d\u043e\u0435 \u043e\u0433\u0440\u0430\u043d\u0438\u0447\u0435\u043d\u0438\u0435 Telegram: \u043f\u043e\u0434\u043e\u0436\u0434\u0438\u0442\u0435 {exc.seconds} \u0441\u0435\u043a."
        elif isinstance(exc, (asyncio.TimeoutError, TimeoutError, OSError, ConnectionError)):
            error = f"\u0412\u0440\u0435\u043c\u0435\u043d\u043d\u0430\u044f \u043e\u0448\u0438\u0431\u043a\u0430 \u043f\u043e\u0434\u043a\u043b\u044e\u0447\u0435\u043d\u0438\u044f ({class_name}): {details}"
        else:
            error = f"\u041e\u0448\u0438\u0431\u043a\u0430 Telegram ({class_name}): {details}"
        result = {"alive": False, "fatal": fatal, "error": error, "error_type": class_name}
        if frozen:
            result["freeze_status"] = "frozen"
            result['error'] = format_freeze_error(result)
        return result

    async def _check_account_freeze_status(self, client) -> dict:
        """Detect Telegram's account-freeze flag without treating transient failures as fatal."""
        try:
            result = await self._run_once(client(functions.help.GetAppConfigRequest(hash=0)))
            if isinstance(result, types.help.AppConfigNotModified):
                return {"freeze_status": "unknown"}

            config = _decode_telegram_json(getattr(result, "config", None))
            config = config if isinstance(config, dict) else {}
            frozen_since = config.get("freeze_since_date") or 0
            if frozen_since:
                payload = {
                    "freeze_status": "frozen",
                    "freeze_since": frozen_since,
                    "freeze_until": config.get("freeze_until_date"),
                    "freeze_appeal_url": config.get("freeze_appeal_url"),
                    "error": "\u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u0437\u0430\u043c\u043e\u0440\u043e\u0436\u0435\u043d Telegram",
                }
                payload['error'] = format_freeze_error(payload)
                return payload
            return {"freeze_status": "active"}
        except Exception as exc:
            if _is_frozen_rpc_error(exc):
                payload = {
                    "freeze_status": "frozen",
                    "error": f"\u0410\u043a\u043a\u0430\u0443\u043d\u0442 \u0437\u0430\u043c\u043e\u0440\u043e\u0436\u0435\u043d Telegram ({type(exc).__name__}): {str(exc).strip() or type(exc).__name__}",
                }
                payload['error'] = format_freeze_error(payload)
                return payload
            logger.info(
                "Freeze status check skipped | error_type=%s | error=%s",
                type(exc).__name__,
                _mask_digits_in_text(str(exc), limit=120),
            )
            return {"freeze_status": "unknown"}

    async def _verify_account_alive_once(self, product_id: int, stored_session_file: Path) -> dict:
        session_file = stored_session_file
        proxy_settings = load_global_proxy()
        client = None
        try:
            session_file = ensure_telethon_compatible_session_file(stored_session_file)
            metadata = self._load_client_metadata(session_file)
            client = self._build_client(session_file, proxy_settings, metadata)
            await self._connect_with_backoff(client, max_retries=6)
            if not await self._run_once(client.is_user_authorized()):
                return {"alive": False, "fatal": True, "error": "\u0422\u043e\u0432\u0430\u0440 \u043d\u0435 \u0430\u0432\u0442\u043e\u0440\u0438\u0437\u043e\u0432\u0430\u043d", "session_path": str(session_file)}

            me = await self._run_once(client.get_me())
            if me is None:
                return {"alive": False, "fatal": False, "error": "Telegram \u043d\u0435 \u0432\u0435\u0440\u043d\u0443\u043b \u0434\u0430\u043d\u043d\u044b\u0435 \u043f\u0440\u043e\u0444\u0438\u043b\u044f", "session_path": str(session_file)}
            freeze = await self._check_account_freeze_status(client)
            if freeze.get("freeze_status") == "frozen":
                return {"alive": False, "fatal": True, "session_path": str(session_file), **freeze}

            if session_file != stored_session_file:
                try:
                    await update_product_session_path(product_id, str(session_file))
                    logger.info(
                        "Product session path normalized | product=%s | old=%s | new=%s",
                        product_id,
                        stored_session_file.name,
                        session_file.name,
                    )
                except Exception:
                    logger.exception("Could not save normalized product session path | product=%s", product_id)

            return {
                "alive": True,
                "fatal": False,
                "session_path": str(session_file),
                "user_id": me.id,
                "phone": me.phone or "",
                "username": me.username or "",
                "first_name": me.first_name or "User",
                "freeze_status": freeze.get("freeze_status", "unknown"),
            }
        except Exception as exc:
            logger.warning(
                "Product session verification failed | product=%s | file=%s | error_type=%s | error=%s",
                product_id,
                session_file.name if session_file else "-",
                type(exc).__name__,
                _mask_digits_in_text(str(exc), limit=160),
            )
            result = self._verification_exception_result(exc)
            result.setdefault("session_path", str(session_file))
            return result
        finally:
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:
                    pass

    async def verify_account_alive(self, product_id: int) -> dict:
        """Connect to a stored session and classify permanent and temporary failures."""
        session_path = await self._get_product_session_path(product_id)
        stored_session_file = Path(session_path) if session_path else None
        if not stored_session_file or not stored_session_file.exists():
            return {"alive": False, "fatal": True, "error": "\u0421\u0435\u0441\u0441\u0438\u044f \u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d\u0430"}

        async with self._get_session_lock(stored_session_file):
            last_result: dict | None = None
            for attempt in range(1, VERIFICATION_ATTEMPTS + 1):
                result = await self._verify_account_alive_once(product_id, stored_session_file)
                if result.get("alive") or not self._is_retryable_verification_result(result):
                    if attempt > 1 and result.get("alive"):
                        logger.info(
                            "Product session verification recovered | product=%s | attempt=%s",
                            product_id,
                            attempt,
                        )
                    return result
                last_result = result
                if attempt < VERIFICATION_ATTEMPTS:
                    delay = min(3.0, 0.8 * attempt)
                    logger.info(
                        "Product session verification retry scheduled | product=%s | attempt=%s | delay=%.1f | error=%s",
                        product_id,
                        attempt,
                        delay,
                        _mask_digits_in_text(str(result.get("error") or ""), limit=160),
                    )
                    await asyncio.sleep(delay)
            return last_result or {"alive": False, "fatal": False, "error": "\u0412\u0440\u0435\u043c\u0435\u043d\u043d\u0430\u044f \u043e\u0448\u0438\u0431\u043a\u0430 \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0438"}


    async def _verify_session_file_alive_once(self, session_file: Path, *, use_proxy: bool = True, proxy_scope: str = "shop") -> dict:
        proxy_settings = load_workout_proxy() if use_proxy and proxy_scope == "workout" else (load_global_proxy() if use_proxy else None)
        client = None
        try:
            metadata = self._load_client_metadata(session_file)
            client = self._build_client(session_file, proxy_settings, metadata)
            await self._connect_with_backoff(client, max_retries=6)
            if not await self._run_once(client.is_user_authorized()):
                return {"alive": False, "fatal": True, "error": "\u0422\u043e\u0432\u0430\u0440 \u043d\u0435 \u0430\u0432\u0442\u043e\u0440\u0438\u0437\u043e\u0432\u0430\u043d", "session_path": str(session_file)}

            if proxy_scope == "workout":
                with contextlib.suppress(Exception):
                    await self._run_once(client(functions.account.UpdateStatusRequest(offline=False)), timeout=8)
                with contextlib.suppress(Exception):
                    await self._run_once(client.get_dialogs(limit=10), timeout=8)

            me = await self._run_once(client.get_me())
            if me is None:
                return {"alive": False, "fatal": False, "error": "Telegram \u043d\u0435 \u0432\u0435\u0440\u043d\u0443\u043b \u0434\u0430\u043d\u043d\u044b\u0435 \u043f\u0440\u043e\u0444\u0438\u043b\u044f", "session_path": str(session_file)}
            freeze = await self._check_account_freeze_status(client)
            if freeze.get("freeze_status") == "frozen":
                return {"alive": False, "fatal": True, "session_path": str(session_file), **freeze}
            return {
                "alive": True,
                "fatal": False,
                "session_path": str(session_file),
                "user_id": me.id,
                "phone": me.phone or "",
                "username": me.username or "",
                "first_name": me.first_name or "User",
                "freeze_status": freeze.get("freeze_status", "unknown"),
            }
        except Exception as exc:
            logger.warning(
                "Uploaded session verification failed | file=%s | error_type=%s | error=%s",
                session_file.name,
                type(exc).__name__,
                _mask_digits_in_text(str(exc), limit=160),
            )
            result = self._verification_exception_result(exc)
            result.setdefault("session_path", str(session_file))
            return result
        finally:
            try:
                if client is not None:
                    await client.disconnect()
            except Exception:
                pass

    async def verify_session_file_alive(self, session_path: str | Path, *, use_proxy: bool = True, proxy_scope: str = "shop") -> dict:
        """Check a raw .session file before creating a product row."""
        source_session_file = Path(session_path)
        if not source_session_file.exists():
            return {"alive": False, "fatal": True, "error": "\u0421\u0435\u0441\u0441\u0438\u044f \u043d\u0435 \u043d\u0430\u0439\u0434\u0435\u043d\u0430"}

        async with self._get_session_lock(source_session_file):
            try:
                session_file = ensure_telethon_compatible_session_file(source_session_file)
            except Exception as exc:
                logger.warning(
                    "Uploaded session compatibility check failed | file=%s | error_type=%s | error=%s",
                    source_session_file.name,
                    type(exc).__name__,
                    _mask_digits_in_text(str(exc), limit=160),
                )
                return self._verification_exception_result(exc)

            last_result: dict | None = None
            for attempt in range(1, VERIFICATION_ATTEMPTS + 1):
                result = await self._verify_session_file_alive_once(session_file, use_proxy=use_proxy, proxy_scope=proxy_scope)
                if result.get("alive") or not self._is_retryable_verification_result(result):
                    if attempt > 1 and result.get("alive"):
                        logger.info(
                            "Uploaded session verification recovered | file=%s | attempt=%s",
                            session_file.name,
                            attempt,
                        )
                    return result
                last_result = result
                if attempt < VERIFICATION_ATTEMPTS:
                    delay = min(3.0, 0.8 * attempt)
                    logger.info(
                        "Uploaded session verification retry scheduled | file=%s | attempt=%s | delay=%.1f | error=%s",
                        session_file.name,
                        attempt,
                        delay,
                        _mask_digits_in_text(str(result.get("error") or ""), limit=160),
                    )
                    await asyncio.sleep(delay)
            return last_result or {"alive": False, "fatal": False, "error": "\u0412\u0440\u0435\u043c\u0435\u043d\u043d\u0430\u044f \u043e\u0448\u0438\u0431\u043a\u0430 \u043f\u0440\u043e\u0432\u0435\u0440\u043a\u0438"}

    async def terminate_other_sessions_from_path(self, session_path: str | Path) -> dict:
        session_file = Path(session_path) if session_path else None
        if not session_file or not session_file.exists():
            return {"ok": False, "error": "Сессия товара не найдена"}
        client = self._build_client(session_file, load_global_proxy())
        try:
            await self._connect_with_backoff(client, max_retries=6)
            if not await client.is_user_authorized():
                return {"ok": False, "error": "Сессия не авторизована"}
            result = await client(GetAuthorizationsRequest())
            authorizations = getattr(result, "authorizations", []) or []
            terminated = 0
            failed = 0
            current = 0
            for authorization in authorizations:
                if getattr(authorization, "current", False):
                    current += 1
                    continue
                auth_hash = getattr(authorization, "hash", None)
                if auth_hash is None:
                    failed += 1
                    continue
                try:
                    await client(ResetAuthorizationRequest(hash=auth_hash))
                    terminated += 1
                    await asyncio.sleep(1)
                except Exception:
                    failed += 1
            return {"ok": True, "total": len(authorizations), "current": current, "terminated": terminated, "failed": failed}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
    async def terminate_other_sessions(self, product_id: int) -> dict:
        """Terminate all active authorizations except the server session itself."""
        session_path = await self._get_product_session_path(product_id)
        if not session_path or not Path(session_path).exists():
            return {"ok": False, "error": "Сессия товара не найдена"}

        proxy_settings = load_global_proxy()
        client = self._build_client(Path(session_path), proxy_settings)
        try:
            await self._connect_with_backoff(client, max_retries=6)
            if not await client.is_user_authorized():
                return {"ok": False, "error": "Сессия не авторизована"}

            result = await client(GetAuthorizationsRequest())
            authorizations = getattr(result, "authorizations", []) or []
            total = len(authorizations)
            current = 0
            terminated = 0
            failed = 0
            for authorization in authorizations:
                if getattr(authorization, "current", False):
                    current += 1
                    continue
                auth_hash = getattr(authorization, "hash", None)
                if auth_hash is None:
                    failed += 1
                    continue
                try:
                    await client(ResetAuthorizationRequest(hash=auth_hash))
                    terminated += 1
                    await asyncio.sleep(1)
                except Exception:
                    failed += 1
                    logger.warning("Could not terminate authorization for product #%s", product_id, exc_info=True)

            return {"ok": True, "total": total, "current": current, "terminated": terminated, "failed": failed}
        except Exception as e:
            return {"ok": False, "error": str(e)}
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass
