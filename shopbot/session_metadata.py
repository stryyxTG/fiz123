from __future__ import annotations

import json
import random
import re
import shutil
import sqlite3
import tempfile
import os
import uuid
import time
import asyncio
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DESKTOP_PROFILES = [
    ("Desktop", "Windows 10"),
    ("Desktop", "Windows 11"),
    ("PC", "Windows 10"),
    ("PC", "Windows 11"),
    ("Laptop", "Windows 10"),
    ("Laptop", "Windows 11"),
    ("Workstation", "Windows 11"),
    ("ThinkPad X1 Carbon", "Windows 11"),
    ("ThinkPad T14", "Windows 10"),
    ("Dell XPS 13", "Windows 11"),
    ("Dell XPS 15", "Windows 11"),
    ("Dell Latitude 7420", "Windows 10"),
    ("HP EliteBook 840", "Windows 11"),
    ("HP ProBook 450", "Windows 10"),
    ("Surface Laptop", "Windows 11"),
    ("Surface Pro", "Windows 11"),
    ("ASUS ZenBook", "Windows 11"),
    ("ASUS ROG Zephyrus", "Windows 11"),
    ("Lenovo Legion", "Windows 11"),
    ("Acer Aspire", "Windows 10"),
    ("MSI Modern", "Windows 11"),
]

DESKTOP_APP_VERSIONS = [
    "7.2.8 x64",
]

DEFAULT_CLIENT_PROFILE = {
    'device_model': 'Desktop', 'system_version': 'Windows 11',
    'app_version': '7.2.8 x64', 'lang_code': 'en', 'system_lang_code': 'en-US',
    'lang_pack': '',
}

def resolve_case_insensitive(path: str | Path) -> Path:
    path = Path(path)
    matches = [p for p in path.parent.iterdir() if p.name.casefold() == path.name.casefold()] if path.parent.exists() else []
    if len(matches) > 1:
        raise ValueError('Неоднозначные имена файлов: различаются только регистром.')
    return matches[0] if matches else path

def snapshot_session_database(source: str | Path, target: str | Path) -> None:
    """Copy committed SQLite state, including WAL, without changing the source."""
    source, target = Path(source), Path(target)
    if not source.is_file():
        raise ValueError('Файл сессии не найден.')
    if source.resolve() == target.resolve():
        raise ValueError('Копия сессии должна иметь отдельный путь.')
    with closing(sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True, timeout=5)) as src:
        if not src.execute("SELECT 1 FROM sqlite_master WHERE name='sessions' AND type='table'").fetchone():
            raise ValueError('В файле нет таблицы Telegram-сессии.')
        row = src.execute('SELECT dc_id, server_address, port, auth_key FROM sessions LIMIT 1').fetchone()
        if not row or not row[0] or not row[1] or not (0 < int(row[2] or 0) <= 65535) or not isinstance(row[3],bytes) or len(row[3]) != 256:
            raise ValueError('Файл не содержит готовой авторизованной Telegram-сессии.')
        with closing(sqlite3.connect(target, timeout=5)) as dest:
            deadline = time.monotonic() + 15
            def progress(status, remaining, total):
                if time.monotonic() >= deadline:
                    raise TimeoutError('Не удалось получить стабильную копию сессии за 15 секунд.')
            src.backup(dest, pages=128, progress=progress, sleep=.05)

async def snapshot_session(source: str | Path, target: str | Path) -> None:
    task = asyncio.create_task(asyncio.to_thread(snapshot_session_database, source, target))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        # Do not release a session lock/delete the temp folder while SQLite still writes.
        try:
            await task
        finally:
            raise


def session_json_path(session_path: str | Path) -> Path:
    path = Path(session_path)
    candidate = path.with_suffix('.json') if path.suffix.lower() == '.session' else Path(f'{path}.json')
    return resolve_case_insensitive(candidate)


def session_original_json_path(session_path: str | Path) -> Path:
    path = Path(session_path)
    candidate = path.with_suffix('.original.json') if path.suffix.lower() == '.session' else Path(f'{path}.original.json')
    return resolve_case_insensitive(candidate)


_TELETHON_SESSION_COLUMNS: list[str] | None = None
_TELETHON_SESSION_VERSION: int = 8


def _installed_telethon_session_shape() -> tuple[list[str], int]:
    global _TELETHON_SESSION_COLUMNS, _TELETHON_SESSION_VERSION
    if _TELETHON_SESSION_COLUMNS:
        return list(_TELETHON_SESSION_COLUMNS), _TELETHON_SESSION_VERSION
    from telethon.sessions.sqlite import CURRENT_VERSION, SQLiteSession

    with tempfile.TemporaryDirectory(prefix="taibot_telethon_session_", ignore_cleanup_errors=True) as temp_dir:
        probe_base = Path(temp_dir) / "probe"
        probe = SQLiteSession(str(probe_base))
        try:
            probe.close()
        except Exception:
            pass
        probe_path = Path(f"{probe_base}.session")
        with closing(sqlite3.connect(str(probe_path))) as db:
            _TELETHON_SESSION_COLUMNS = [row[1] for row in db.execute("PRAGMA table_info(sessions)").fetchall()]
    _TELETHON_SESSION_VERSION = int(CURRENT_VERSION)
    return list(_TELETHON_SESSION_COLUMNS or []), _TELETHON_SESSION_VERSION


def ensure_telethon_session_tables(session_path: str | Path, telethon_version: int) -> None:
    try:
        with closing(sqlite3.connect(str(session_path))) as db:
            columns = [row[1] for row in db.execute("PRAGMA table_info(version)").fetchall()]
            if columns != ["version"]:
                db.execute("DROP TABLE IF EXISTS version")
                db.execute("CREATE TABLE version (version integer primary key)")
            db.execute("DELETE FROM version")
            db.execute("INSERT INTO version (version) VALUES (?)", (int(telethon_version),))
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS entities (
                    id integer primary key,
                    hash integer not null,
                    username text,
                    phone integer,
                    name text,
                    date integer
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS sent_files (
                    md5_digest blob,
                    file_size integer,
                    type integer,
                    id integer,
                    hash integer,
                    primary key(md5_digest, file_size, type)
                )
                """
            )
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS update_state (
                    id integer primary key,
                    pts integer,
                    qts integer,
                    date integer,
                    seq integer
                )
                """
            )
            db.commit()
    except sqlite3.DatabaseError:
        return


def ensure_telethon_compatible_session_file(session_path: str | Path) -> Path:
    path = Path(session_path)
    if path.suffix.lower() != ".session":
        path = Path(f"{path}.session")
    path = resolve_case_insensitive(path)
    if not path.exists():
        return path
    if path.suffix != '.session':
        canonical = path.with_name(f'{path.stem}.telethon.session')
        snapshot_session_database(path, canonical)
        copy_session_metadata(path, canonical)
        path = canonical

    expected_columns, telethon_version = _installed_telethon_session_shape()
    if not expected_columns:
        return path

    try:
        with closing(sqlite3.connect(str(path))) as source_db:
            source_db.row_factory = sqlite3.Row
            table = source_db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='sessions'"
            ).fetchone()
            if not table:
                raise ValueError('В файле нет таблицы Telegram-сессии.')
            source_columns = [row[1] for row in source_db.execute("PRAGMA table_info(sessions)").fetchall()]
            required = {"dc_id", "server_address", "port", "auth_key"}
            if not required.issubset(set(source_columns)):
                raise ValueError('Неподдерживаемая структура Telegram-сессии.')
            stored = source_db.execute('SELECT auth_key FROM sessions LIMIT 1').fetchone()
            if not stored or not isinstance(stored[0],bytes) or len(stored[0]) != 256:
                raise ValueError('В файле нет готовой авторизации Telegram.')
            if source_columns == expected_columns:
                ensure_telethon_session_tables(path, telethon_version)
                return path
            row = source_db.execute("SELECT * FROM sessions LIMIT 1").fetchone()
            if row is None:
                return path
    except sqlite3.DatabaseError as exc:
        raise ValueError('Повреждённый файл Telegram-сессии.') from exc

    target = path.with_name(f"{path.stem}.telethon.session")
    try:
        snapshot_session_database(path,target)
        with closing(sqlite3.connect(str(target))) as db:
            db.row_factory = sqlite3.Row
            columns = [info[1] for info in db.execute("PRAGMA table_info(sessions)").fetchall()]
            row = db.execute("SELECT * FROM sessions LIMIT 1").fetchone()
            if row is None:
                return path
            values = {column: row[column] for column in columns}
            db.execute("DROP TABLE sessions")
            column_defs = []
            for column in expected_columns:
                if column == "dc_id":
                    column_defs.append("dc_id integer primary key")
                elif column == "server_address":
                    column_defs.append("server_address text")
                elif column in {"port", "takeout_id"}:
                    column_defs.append(f"{column} integer")
                else:
                    column_defs.append(f"{column} blob")
            db.execute(f"CREATE TABLE sessions ({', '.join(column_defs)})")
            placeholders = ", ".join("?" for _ in expected_columns)
            db.execute(
                f"INSERT INTO sessions ({', '.join(expected_columns)}) VALUES ({placeholders})",
                tuple(values.get(column) for column in expected_columns),
            )
            db.commit()
        ensure_telethon_session_tables(target, telethon_version)
        copy_session_metadata(path, target)
        return target
    except sqlite3.DatabaseError as exc:
        raise ValueError('Не удалось подготовить совместимую копию Telegram-сессии.') from exc


def upload_leaf_name(value: object) -> str:
    return str(value or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def normalize_match_key(value: object) -> str:
    text = Path(upload_leaf_name(value)).stem.casefold()
    text = re.sub(r"(?:\.session|\.json)$", "", text)
    return re.sub(r"[^a-z0-9]+", "", text)


def match_key_candidates(value: object) -> set[str]:
    text = upload_leaf_name(value)
    normalized = normalize_match_key(text)
    keys = {normalized} if normalized else set()
    for digits in re.findall(r"\d{5,}", Path(text).stem):
        keys.add(digits)
    return keys


def metadata_match_keys(file_name: str | Path, metadata: dict[str, Any] | None = None) -> set[str]:
    keys = match_key_candidates(file_name)
    metadata = metadata or {}
    for key in ("phone", "user_id", "telegram_id", "id", "session_file", "session"):
        value = metadata.get(key)
        if value:
            keys.update(match_key_candidates(value))
    return {key for key in keys if key}


def random_desktop_profile() -> dict[str, Any]:
    device_model, system_version = random.choice(DESKTOP_PROFILES)
    return {
        "device_model": device_model,
        "system_version": system_version,
        "app_version": random.choice(DESKTOP_APP_VERSIONS),
        "lang_code": "en",
        "system_lang_code": "en-US",
        "lang_pack": "tdesktop",
    }


def _first_value(raw: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = raw.get(key)
        if value not in (None, ""):
            return value
    return None


def _usable_api_secret(value: Any) -> bool:
    if value in (None, ""):
        return False
    if isinstance(value, str) and value.strip().casefold() in {"null", "none"}:
        return False
    return True


def _first_api_secret(raw: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = raw.get(key)
        if _usable_api_secret(value):
            return value
    return None


TWOFA_PASSWORD_KEYS = (
    "password",
    "2FA",
    "2fa",
    "2fa_password",
    "twofa_password",
    "twoFA",
    "twofa",
    "cloud_password",
)


def _normalize_twofa_password(value: Any) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or stripped.casefold() in {"null", "none", "false", "no", "-"}:
            return None
        return stripped
    return None


def _first_twofa_password(raw: dict[str, Any]) -> str | None:
    for key in TWOFA_PASSWORD_KEYS:
        if key not in raw:
            continue
        password = _normalize_twofa_password(raw.get(key))
        if password:
            return password
    return None


def _flatten_common_metadata(raw: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for key in ("app", "client", "telegram", "telethon", "authorization", "account"):
        value = raw.get(key)
        if isinstance(value, dict):
            merged.update(value)
    merged.update(raw)
    return merged


def normalize_session_metadata(
    raw: dict[str, Any] | None,
    *,
    default_api_id: int,
    default_api_hash: str,
    fallback_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if raw is not None and not isinstance(raw, dict):
        raise ValueError('Метаданные JSON должны быть объектом.')
    raw = _flatten_common_metadata(raw or {})
    profile = dict(DEFAULT_CLIENT_PROFILE)
    profile.update(fallback_profile or {})
    pairs = []
    for id_key, hash_key in (('app_id','app_hash'), ('api_id','api_hash'), ('appId','appHash'), ('apiId','apiHash')):
        supplied_id, supplied_hash = raw.get(id_key), raw.get(hash_key)
        if supplied_id in (None, '') and not _usable_api_secret(supplied_hash):
            continue
        if supplied_id in (None, '') or not _usable_api_secret(supplied_hash):
            raise ValueError(f'Неполная пара {id_key}/{hash_key} в JSON. Укажите оба значения.')
        try:
            number = int(supplied_id)
            if isinstance(supplied_id, bool) or number <= 0 or str(supplied_id).strip() != str(number):
                raise ValueError()
        except (TypeError, ValueError, OverflowError):
            raise ValueError(f'Некорректный {id_key} в JSON.') from None
        pairs.append((number, str(supplied_hash).strip()))
    if len(set(pairs)) > 1:
        raise ValueError('Конфликтующие пары API ID/hash в JSON.')
    if pairs:
        api_id, api_hash = pairs[0]
    else:
        api_id, api_hash = int(default_api_id), str(default_api_hash).strip()
    if api_id <= 0 or not api_hash:
        raise ValueError('Не задана действительная пара API ID/hash.')

    profile.update(
        {
            "api_id": api_id,
            "api_hash": api_hash,
            "device_model": str(_first_value(raw, "device_model", "deviceModel", "device") or profile["device_model"]),
            "system_version": str(_first_value(raw, "system_version", "systemVersion", "sdk") or profile["system_version"]),
            "app_version": str(_first_value(raw, "app_version", "appVersion") or profile["app_version"]),
            "lang_code": str(raw.get('lang_code') or profile['lang_code']),
            "system_lang_code": str(raw.get('system_lang_code') or profile['system_lang_code']),
            "lang_pack": str(raw.get('lang_pack') or profile['lang_pack']),
        }
    )

    optional_map = {
        "phone": ("phone", "phone_number"),
        "user_id": ("user_id", "telegram_id", "id"),
        "username": ("username",),
        "first_name": ("first_name", "firstName"),
        "last_name": ("last_name", "lastName"),
        "session_file": ("session_file", "session"),
    }
    for target_key, aliases in optional_map.items():
        value = _first_value(raw, *aliases)
        if value not in (None, ""):
            profile[target_key] = value
    twofa_password = _first_twofa_password(raw)
    if twofa_password:
        profile["twofa_password"] = twofa_password

    if raw.get('created_at'):
        profile['created_at'] = raw['created_at']
    elif "created_at" not in profile:
        profile["created_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return profile


def serialize_session_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    serialized = dict(metadata)
    api_id = serialized.pop("api_id", None)
    if api_id not in (None, "") and "app_id" not in serialized:
        serialized["app_id"] = api_id
    api_hash = serialized.pop("api_hash", None)
    app_hash = serialized.get("app_hash")
    if _usable_api_secret(app_hash):
        serialized["app_hash"] = str(app_hash)
    elif _usable_api_secret(api_hash):
        serialized["app_hash"] = str(api_hash)
    else:
        serialized.pop("app_hash", None)
    device_model = serialized.pop("device_model", None)
    if device_model not in (None, "") and "device" not in serialized:
        serialized["device"] = device_model
    system_version = serialized.pop("system_version", None)
    if system_version not in (None, "") and "sdk" not in serialized:
        serialized["sdk"] = system_version
    twofa_password = serialized.pop("twofa_password", None)
    if "twoFA" not in serialized:
        serialized["twoFA"] = twofa_password if twofa_password not in (None, "") else None
    return serialized


def load_metadata_file(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def load_session_metadata(
    session_path: str | Path,
    *,
    default_api_id: int,
    default_api_hash: str,
) -> dict[str, Any]:
    path = session_json_path(session_path)
    raw = load_metadata_file(path) if path.exists() else {}
    if not isinstance(raw, dict):
        raise ValueError('Метаданные JSON должны быть объектом.')
    if not raw.get('created_at'):
        source = path if path.exists() else Path(session_path)
        if source.exists():
            raw['created_at'] = datetime.fromtimestamp(source.stat().st_mtime, timezone.utc).isoformat(timespec='seconds')
    return normalize_session_metadata(raw, default_api_id=default_api_id, default_api_hash=default_api_hash)


def write_session_metadata(
    session_path: str | Path,
    metadata: dict[str, Any] | None,
    *,
    default_api_id: int,
    default_api_hash: str,
    extra: dict[str, Any] | None = None,
) -> Path:
    normalized = normalize_session_metadata(
        metadata,
        default_api_id=default_api_id,
        default_api_hash=default_api_hash,
    )
    if extra:
        normalized.update({key: value for key, value in extra.items() if value not in (None, "")})
    path = session_json_path(session_path)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        temporary.write_text(json.dumps(serialize_session_metadata(normalized), ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def write_original_session_json(session_path: str | Path, content: str | bytes) -> Path:
    path = session_original_json_path(session_path)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_bytes(content.encode("utf-8"))
    return path


def copy_session_metadata(source_session_path: str | Path, target_session_path: str | Path) -> Path | None:
    source = session_json_path(source_session_path)
    copied: Path | None = None
    if source.exists():
        target = session_json_path(target_session_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        copied = target
    original_source = session_original_json_path(source_session_path)
    if original_source.exists():
        original_target = session_original_json_path(target_session_path)
        original_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original_source, original_target)
        copied = original_target
    return copied
