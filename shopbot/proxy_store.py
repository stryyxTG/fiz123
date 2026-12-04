from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .paths import DATA_DIR

PROXY_PATH = DATA_DIR / "global_proxy.json"
RESELL_PROXY_PATH = DATA_DIR / "resell_proxy.json"
WORKOUT_PROXY_PATH = DATA_DIR / "workout_proxy.json"


def load_global_proxy() -> dict[str, Any] | None:
    if not PROXY_PATH.exists():
        return None
    try:
        data = json.loads(PROXY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data or None


def save_global_proxy(proxy_settings: dict[str, Any] | None) -> None:
    if not proxy_settings:
        if PROXY_PATH.exists():
            PROXY_PATH.unlink()
        return
    PROXY_PATH.write_text(json.dumps(proxy_settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _normalize_proxy_pool_data(data: Any) -> list[dict[str, Any]]:
    if not data:
        return []
    if isinstance(data, dict) and isinstance(data.get("proxies"), list):
        return [dict(item) for item in data["proxies"] if isinstance(item, dict) and item]
    if isinstance(data, list):
        return [dict(item) for item in data if isinstance(item, dict) and item]
    if isinstance(data, dict):
        # Backward compatibility: old data/resell_proxy.json stored one proxy dict.
        return [dict(data)]
    return []


def load_resell_proxies() -> list[dict[str, Any]]:
    if not RESELL_PROXY_PATH.exists():
        return []
    try:
        data = json.loads(RESELL_PROXY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return []
    return _normalize_proxy_pool_data(data)


def save_resell_proxies(proxies: list[dict[str, Any]] | None) -> None:
    clean = [dict(proxy) for proxy in (proxies or []) if isinstance(proxy, dict) and proxy]
    if not clean:
        if RESELL_PROXY_PATH.exists():
            RESELL_PROXY_PATH.unlink()
        return
    RESELL_PROXY_PATH.write_text(
        json.dumps({"proxies": clean}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_resell_proxy() -> dict[str, Any] | None:
    """Return the first resell proxy for legacy single-proxy call sites."""
    proxies = load_resell_proxies()
    return proxies[0] if proxies else None


def save_resell_proxy(proxy_settings: dict[str, Any] | None) -> None:
    """Legacy single-proxy writer. New resell UI should use save_resell_proxies."""
    if not proxy_settings:
        save_resell_proxies([])
        return
    save_resell_proxies([dict(proxy_settings)])

def load_workout_proxy() -> dict[str, Any] | None:
    if not WORKOUT_PROXY_PATH.exists():
        return None
    try:
        data = json.loads(WORKOUT_PROXY_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data or None


def save_workout_proxy(proxy_settings: dict[str, Any] | None) -> None:
    if not proxy_settings:
        if WORKOUT_PROXY_PATH.exists():
            WORKOUT_PROXY_PATH.unlink()
        return
    WORKOUT_PROXY_PATH.write_text(json.dumps(proxy_settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
