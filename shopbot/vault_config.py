"""Only settings used by the number vault; no shop access gates."""
import os
from dataclasses import dataclass

from .config import _load_raw_config


@dataclass(slots=True)
class VaultSettings:
    bot_token: str
    admin_ids: set[int]
    api_id: int
    api_hash: str
    log_channel_id: int = 0


def load_settings() -> VaultSettings:
    raw = _load_raw_config()

    def value(key, alias=None, default=''):
        return os.getenv(key) or raw.get(key) or raw.get(alias) or default

    ids = value('ADMIN_IDS', 'owner_id', [])
    if isinstance(ids, str):
        admins = {int(item.strip()) for item in ids.split(',') if item.strip()}
    elif isinstance(ids, (int, float)):
        admins = {int(ids)}
    else:
        admins = {int(item) for item in ids}
    result = VaultSettings(
        bot_token=str(value('BOT_TOKEN', 'bot_token')).strip(),
        admin_ids=admins,
        api_id=int(value('API_ID', 'api_id', 0)),
        api_hash=str(value('API_HASH', 'api_hash')).strip(),
        log_channel_id=int(value('LOG_CHANNEL_ID', 'log_channel_id', 0)),
    )
    missing = [key for key, present in (
        ('BOT_TOKEN', result.bot_token), ('ADMIN_IDS', result.admin_ids),
        ('API_ID', result.api_id), ('API_HASH', result.api_hash)) if not present]
    if missing:
        raise RuntimeError('Заполните конфиг: ' + ', '.join(missing))
    return result
