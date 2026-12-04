from __future__ import annotations

import logging
import os
import sys
from datetime import datetime, timezone, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .paths import LOG_DIR


DISPLAY_TZ = timezone(timedelta(hours=3), "МСК")


class LoggerPrefixFilter(logging.Filter):
    def __init__(self, prefix: str):
        super().__init__()
        self.prefix = prefix

    def filter(self, record: logging.LogRecord) -> bool:
        return record.name == self.prefix or record.name.startswith(f"{self.prefix}.")


class BotLogFormatter(logging.Formatter):
    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        dt = datetime.fromtimestamp(record.created, DISPLAY_TZ)
        if datefmt:
            return dt.strftime(datefmt)
        return dt.isoformat(timespec="milliseconds")


def _handler(handler: logging.Handler, level: int, formatter: logging.Formatter) -> logging.Handler:
    handler.setLevel(level)
    handler.setFormatter(formatter)
    return handler


def _resolve_log_level(default: int = logging.INFO) -> int:
    raw = (os.getenv("LOG_LEVEL") or os.getenv("TAIBOT_LOG_LEVEL") or "").strip().upper()
    if not raw:
        return default
    if raw.isdigit():
        return int(raw)
    return int(getattr(logging, raw, default))


def configure_logging(*, level: int | None = None) -> None:
    level = _resolve_log_level(logging.INFO if level is None else level)
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    main_log = LOG_DIR / "bot.log"
    error_log = LOG_DIR / "errors.log"
    shop_log = LOG_DIR / "shop.log"
    resell_log = LOG_DIR / "resell.log"
    audit_log = LOG_DIR / "audit.log"
    formatter = BotLogFormatter(
        "%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s"
    )

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.setLevel(logging.DEBUG)

    shop_handler = _handler(
        RotatingFileHandler(shop_log, maxBytes=10 * 1024 * 1024, backupCount=14, encoding="utf-8"),
        logging.INFO,
        formatter,
    )
    shop_handler.addFilter(LoggerPrefixFilter("shopbot.shop"))
    resell_handler = _handler(
        RotatingFileHandler(resell_log, maxBytes=10 * 1024 * 1024, backupCount=14, encoding="utf-8"),
        logging.INFO,
        formatter,
    )
    resell_handler.addFilter(LoggerPrefixFilter("shopbot.resell"))
    audit_handler = _handler(
        RotatingFileHandler(audit_log, maxBytes=10 * 1024 * 1024, backupCount=21, encoding="utf-8"),
        logging.INFO,
        formatter,
    )
    audit_handler.addFilter(LoggerPrefixFilter("shopbot.audit"))
    console_handler = _handler(logging.StreamHandler(sys.stdout), level, formatter)
    handlers: list[logging.Handler] = [
        console_handler,
        _handler(RotatingFileHandler(main_log, maxBytes=10 * 1024 * 1024, backupCount=7, encoding="utf-8"), level, formatter),
        _handler(RotatingFileHandler(error_log, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"), logging.ERROR, formatter),
        shop_handler,
        resell_handler,
        audit_handler,
    ]
    for handler in handlers:
        root_logger.addHandler(handler)

    for noisy_logger in ("aiogram.event", "aiogram.dispatcher", "telethon.network", "telethon.extensions"):
        logging.getLogger(noisy_logger).setLevel(logging.WARNING)

    for app_logger in ("shopbot", "shopbot.shop", "shopbot.resell", "shopbot.audit"):
        target = logging.getLogger(app_logger)
        target.setLevel(logging.DEBUG)
        target.propagate = True

    logging.getLogger("shopbot").info(
        "Logging configured | level=%s | dir=%s | stdout=true | files=bot.log,errors.log,shop.log,resell.log,audit.log",
        logging.getLevelName(level),
        Path(LOG_DIR),
    )
