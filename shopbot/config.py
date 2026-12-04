from __future__ import annotations
import json
import os
from dataclasses import dataclass
from pathlib import Path


ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config.local.json"
ENV_CONFIG_PATH = ROOT_DIR / "config.local.env"


@dataclass(slots=True)
class Settings:
    bot_token: str
    admin_ids: set[int]
    api_id: int
    api_hash: str
    cryptopay_token: str = ""
    xrocket_token: str = ""
    xrocket_legacy_token: str = ""
    heleket_merchant_id: str = ""
    heleket_api_key: str = ""
    xrocket_asset: str = "USDT"
    xrocket_api_base: str = "https://pay.api.xrocket.exchange"
    shop_title: str = "Telegram Product Shop"
    currency: str = "$"
    cryptopay_fiat: str = "USD"
    apifragment_token: str = ""
    apifragment_api_base: str = "https://apifragment.online"
    apifragment_payment_method: str = "usdt_ton"
    fragment_success_notify_chat_id: int = 0
    log_channel_id: int = -1003630251872
    market_log_channel_id: int = 0
    resell_upload_notify_chat_id: int = 0
    withdraw_notify_chat_id: int = 0
    required_channel_enabled: bool = False
    required_channel_id: int = 0
    required_channel_url: str = ""
    resell_required_channel_enabled: bool = False
    resell_required_channel_id: int = 0
    resell_required_channel_url: str = ""
    support_username: str = "@Ghost_Aura"
    support_url: str = ""
    reviews_url: str = ""
    resell_2fa_password: str = ""
    resell_reauth_method: str = "code"
    resell_qr_logout_delay_seconds: float = 8.0
    resell_desktop_app_version: str = "7.3.5 x64"

    @property
    def primary_admin_id(self) -> int:
        return next(iter(self.admin_ids))


def _load_raw_config() -> dict:
    if ENV_CONFIG_PATH.exists():
        from dotenv import dotenv_values
        return {key: value for key, value in dotenv_values(ENV_CONFIG_PATH).items() if value is not None}
    if CONFIG_PATH.exists():
        return json.loads(_strip_json_comments(CONFIG_PATH.read_text(encoding="utf-8-sig")))
    return {}


def _strip_json_comments(text: str) -> str:
    """Remove # comments outside JSON strings, preserving escaped quotes."""
    result = []
    in_string = escaped = in_comment = False
    for char in text:
        if in_comment:
            if char in "\r\n":
                in_comment = False
                result.append(char)
        elif in_string:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '#':
            in_comment = True
        else:
            result.append(char)
            if char == '"':
                in_string = True
    return "".join(result)


def load_settings() -> Settings:
    raw = _load_raw_config()
    # Supports the former one-user config during the transition to start.py.
    bot_token = (os.getenv("BOT_TOKEN") or raw.get("BOT_TOKEN") or raw.get("bot_token") or "").strip()
    admin_ids_raw = raw.get("ADMIN_IDS") or os.getenv("ADMIN_IDS") or raw.get("owner_id") or []
    if isinstance(admin_ids_raw, str):
        admin_ids = {int(item.strip()) for item in admin_ids_raw.split(",") if item.strip().isdigit()}
    elif isinstance(admin_ids_raw, (int, float)):
        admin_ids = {int(admin_ids_raw)}
    else:
        admin_ids = {int(item) for item in admin_ids_raw}

    api_id = int(os.getenv("API_ID") or raw.get("API_ID") or raw.get("api_id") or 0)
    api_hash = (os.getenv("API_HASH") or raw.get("API_HASH") or raw.get("api_hash") or "").strip()
    cryptopay_token = (os.getenv("CRYPTOPAY_TOKEN") or raw.get("CRYPTOPAY_TOKEN") or "").strip()
    xrocket_token = (os.getenv("XROCKET_TOKEN") or raw.get("XROCKET_TOKEN") or "").strip()
    xrocket_legacy_token = (os.getenv("XROCKET_LEGACY_TOKEN") or raw.get("XROCKET_LEGACY_TOKEN") or "").strip()
    if xrocket_token.lower().startswith("bearer "):
        xrocket_token = xrocket_token[7:].strip()
    heleket_merchant_id = (os.getenv("HELEKET_MERCHANT_ID") or raw.get("HELEKET_MERCHANT_ID") or "").strip()
    heleket_api_key = (os.getenv("HELEKET_API_KEY") or raw.get("HELEKET_API_KEY") or "").strip()
    xrocket_asset = (os.getenv("XROCKET_CURRENCY") or raw.get("XROCKET_CURRENCY") or os.getenv("XROCKET_ASSET") or raw.get("XROCKET_ASSET") or "USDT").strip().upper()
    xrocket_api_base = (os.getenv("XROCKET_API_URL") or raw.get("XROCKET_API_URL") or os.getenv("XROCKET_API_BASE") or raw.get("XROCKET_API_BASE") or "https://pay.api.xrocket.exchange").strip().rstrip("/")
    if xrocket_api_base in {"https://pay.xrocket.tg", "http://pay.xrocket.tg"}:
        xrocket_api_base = "https://pay.api.xrocket.exchange"
    shop_title = (os.getenv("SHOP_TITLE") or raw.get("SHOP_TITLE") or "Telegram Product Shop").strip()
    currency = (os.getenv("CURRENCY") or raw.get("CURRENCY") or "$").strip()
    cryptopay_fiat = (os.getenv("CRYPTOPAY_FIAT") or raw.get("CRYPTOPAY_FIAT") or "USD").strip().upper()
    apifragment_token = (os.getenv("APIFRAGMENT_TOKEN") or os.getenv("API_FRAGMENT_TOKEN") or raw.get("APIFRAGMENT_TOKEN") or raw.get("API_FRAGMENT_TOKEN") or "").strip()
    if apifragment_token.lower().startswith("bearer "):
        apifragment_token = apifragment_token[7:].strip()
    apifragment_api_base = (os.getenv("APIFRAGMENT_API_BASE") or os.getenv("API_FRAGMENT_API_BASE") or raw.get("APIFRAGMENT_API_BASE") or raw.get("API_FRAGMENT_API_BASE") or "https://apifragment.online").strip().rstrip("/")
    apifragment_payment_method = (os.getenv("APIFRAGMENT_PAYMENT_METHOD") or os.getenv("API_FRAGMENT_PAYMENT_METHOD") or raw.get("APIFRAGMENT_PAYMENT_METHOD") or raw.get("API_FRAGMENT_PAYMENT_METHOD") or "usdt_ton").strip().lower()
    if apifragment_payment_method not in {"ton", "usdt_ton"}:
        apifragment_payment_method = "usdt_ton"
    fragment_success_notify_chat_id = _parse_int(os.getenv("FRAGMENT_SUCCESS_NOTIFY_CHAT_ID") or raw.get("FRAGMENT_SUCCESS_NOTIFY_CHAT_ID"), 0)
    log_channel_id = _parse_int(os.getenv("LOG_CHANNEL_ID") or raw.get("LOG_CHANNEL_ID"), -1003630251872)
    market_log_channel_id = _parse_int(os.getenv("MARKET_LOG_CHANNEL_ID") or raw.get("MARKET_LOG_CHANNEL_ID"), 0)
    resell_upload_notify_chat_id = _parse_int(os.getenv("RESELL_UPLOAD_NOTIFY_CHAT_ID") or raw.get("RESELL_UPLOAD_NOTIFY_CHAT_ID"), 0)
    withdraw_notify_chat_id = _parse_int(os.getenv("WITHDRAW_NOTIFY_CHAT_ID") or raw.get("WITHDRAW_NOTIFY_CHAT_ID"), 0)
    required_channel_enabled = _parse_bool(os.getenv("REQUIRED_CHANNEL_ENABLED") or raw.get("REQUIRED_CHANNEL_ENABLED"), False)
    required_channel_id = _parse_int(os.getenv("REQUIRED_CHANNEL_ID") or raw.get("REQUIRED_CHANNEL_ID"), 0)
    required_channel_url = _telegram_profile_url(os.getenv("REQUIRED_CHANNEL_URL") or raw.get("REQUIRED_CHANNEL_URL"))
    resell_required_channel_enabled = _parse_bool(os.getenv("RESELL_REQUIRED_CHANNEL_ENABLED") or raw.get("RESELL_REQUIRED_CHANNEL_ENABLED"), False)
    resell_required_channel_id = _parse_int(os.getenv("RESELL_REQUIRED_CHANNEL_ID") or raw.get("RESELL_REQUIRED_CHANNEL_ID"), 0)
    resell_required_channel_url = _telegram_profile_url(os.getenv("RESELL_REQUIRED_CHANNEL_URL") or raw.get("RESELL_REQUIRED_CHANNEL_URL"))
    support_username = (os.getenv("SUPPORT_USERNAME") or raw.get("SUPPORT_USERNAME") or "@Ghost_Aura").strip()
    support_url = _telegram_profile_url(os.getenv("SUPPORT_URL") or raw.get("SUPPORT_URL") or support_username)
    # The reviews channel is configured per deployment.  Keep the local config
    # authoritative so an obsolete environment value cannot redirect buyers.
    reviews_url = _telegram_profile_url(raw.get("REVIEWS_URL") or os.getenv("REVIEWS_URL"))
    resell_2fa_password = (os.getenv("RESELL_2FA_PASSWORD") or raw.get("RESELL_2FA_PASSWORD") or "").strip()
    if resell_2fa_password == "-":
        resell_2fa_password = ""
    resell_reauth_method = (os.getenv("RESELL_REAUTH_METHOD") or raw.get("RESELL_REAUTH_METHOD") or "code").strip().casefold()
    if resell_reauth_method not in {"code", "qr"}:
        resell_reauth_method = "code"
    resell_qr_logout_delay_seconds = _parse_float(os.getenv("RESELL_QR_LOGOUT_DELAY_SECONDS") or raw.get("RESELL_QR_LOGOUT_DELAY_SECONDS"), 8.0)
    resell_desktop_app_version = (os.getenv("RESELL_DESKTOP_APP_VERSION") or raw.get("RESELL_DESKTOP_APP_VERSION") or "7.3.5 x64").strip() or "7.3.5 x64"
    missing = []
    if not bot_token:
        missing.append("BOT_TOKEN")
    if not admin_ids:
        missing.append("ADMIN_IDS")
    if not api_id:
        missing.append("API_ID")
    if not api_hash:
        missing.append("API_HASH")
    if required_channel_enabled and not required_channel_id:
        missing.append("REQUIRED_CHANNEL_ID")
    if required_channel_enabled and not required_channel_url:
        missing.append("REQUIRED_CHANNEL_URL")
    if missing:
        raise RuntimeError(
            "Missing config values: " + ", ".join(missing) + f". Fill {ENV_CONFIG_PATH.name if ENV_CONFIG_PATH.exists() else CONFIG_PATH.name}."
        )

    return Settings(
        bot_token=bot_token,
        admin_ids=admin_ids,
        api_id=api_id,
        api_hash=api_hash,
        cryptopay_token=cryptopay_token,
        xrocket_token=xrocket_token,
        xrocket_legacy_token=xrocket_legacy_token,
        heleket_merchant_id=heleket_merchant_id,
        heleket_api_key=heleket_api_key,
        xrocket_asset=xrocket_asset,
        xrocket_api_base=xrocket_api_base,
        shop_title=shop_title,
        currency=currency,
        cryptopay_fiat=cryptopay_fiat,
        apifragment_token=apifragment_token,
        apifragment_api_base=apifragment_api_base,
        apifragment_payment_method=apifragment_payment_method,
        fragment_success_notify_chat_id=fragment_success_notify_chat_id,
        log_channel_id=log_channel_id,
        market_log_channel_id=market_log_channel_id,
        resell_upload_notify_chat_id=resell_upload_notify_chat_id,
        withdraw_notify_chat_id=withdraw_notify_chat_id,
        required_channel_enabled=required_channel_enabled,
        required_channel_id=required_channel_id,
        required_channel_url=required_channel_url,
        resell_required_channel_enabled=resell_required_channel_enabled,
        resell_required_channel_id=resell_required_channel_id,
        resell_required_channel_url=resell_required_channel_url,
        support_username=support_username,
        support_url=support_url,
        reviews_url=reviews_url,
        resell_2fa_password=resell_2fa_password,
        resell_reauth_method=resell_reauth_method,
        resell_qr_logout_delay_seconds=resell_qr_logout_delay_seconds,
        resell_desktop_app_version=resell_desktop_app_version,
    )


def _parse_bool(value, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "y", "on", "да"}


def _parse_float(value, default: float) -> float:
    if value is None:
        return default
    try:
        parsed = float(str(value).replace(",", ".").strip())
    except Exception:
        return default
    return parsed if parsed > 0 else default


def _parse_int(value, default: int) -> int:
    if value is None:
        return default
    try:
        return int(str(value).strip())
    except Exception:
        return default


def _telegram_profile_url(value: str | None) -> str:
    raw_value = (value or "").strip()
    if not raw_value:
        return ""
    if raw_value.startswith(("https://", "http://", "tg://")):
        return raw_value
    return f"https://t.me/{raw_value.lstrip('@')}"
