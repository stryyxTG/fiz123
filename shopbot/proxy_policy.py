"""Account clients must never fall back to a direct Telegram connection."""
import logging

logger=logging.getLogger(__name__)
class ProxyRequiredError(RuntimeError):
    pass

def require_proxy(settings):
    if not isinstance(settings,dict) or not settings:
        raise ProxyRequiredError('Прокси обязателен. Настройте его в админке; прямое подключение запрещено.')
    from .proxy_utils import normalize_proxy_settings
    try:
        normalized=normalize_proxy_settings(settings)
    except Exception:
        raise ProxyRequiredError('Некорректные настройки прокси. Подключение остановлено; исправьте прокси в админке.') from None
    if normalized is None:
        raise ProxyRequiredError('Тип прокси не поддерживается. Прямое подключение запрещено.')
    logger.info('Account proxy required | type=%s | host=%s | port=%s',normalized['type'],normalized['host'],normalized['port'])
    return normalized
