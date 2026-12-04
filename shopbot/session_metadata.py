from __future__ import annotations

import json
import random
import re
import shutil
import sqlite3
import tempfile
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


def session_json_path(session_path: str | Path) -> Path:
    path = Path(session_path)
    if path.suffix == ".session":
        return path.with_suffix(".json")
    return Path(f"{path}.json")


def session_original_json_path(session_path: str | Path) -> Path:
    path = Path(session_path)
    if path.suffix == ".session":
        return path.with_suffix(".original.json")
    return Path(f"{path}.original.json")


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
    if path.suffix != ".session":
        path = Path(f"{path}.session")
    if not path.exists():
        return path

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
                return path
            source_columns = [row[1] for row in source_db.execute("PRAGMA table_info(sessions)").fetchall()]
            if source_columns == expected_columns:
                ensure_telethon_session_tables(path, telethon_version)
                return path
            required = {"dc_id", "server_address", "port", "auth_key"}
            if not required.issubset(set(source_columns)):
                return path
            row = source_db.execute("SELECT * FROM sessions LIMIT 1").fetchone()
            if row is None:
                return path
    except sqlite3.DatabaseError:
        return path

    target = path.with_name(f"{path.stem}.telethon.session")
    try:
        with closing(sqlite3.connect(str(path))) as source_db, closing(sqlite3.connect(str(target))) as target_db:
            source_db.backup(target_db)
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
    except sqlite3.DatabaseError:
        return path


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
    raw = _flatten_common_metadata(raw or {})
    profile = dict(fallback_profile or random_desktop_profile())

    api_id = _first_value(raw, "api_id", "app_id", "apiId", "appId")
    api_hash = _first_api_secret(raw, "api_hash", "app_hash", "apiHash", "appHash")
    try:
        api_id = int(api_id) if api_id else int(default_api_id)
    except Exception:
        api_id = int(default_api_id)

    profile.update(
        {
            "api_id": api_id,
            "api_hash": str(api_hash or default_api_hash),
            "device_model": str(_first_value(raw, "device_model", "deviceModel", "device") or profile["device_model"]),
            "system_version": str(_first_value(raw, "system_version", "systemVersion", "sdk") or profile["system_version"]),
            "app_version": str(_first_value(raw, "app_version", "appVersion") or profile["app_version"]),
            "lang_code": "en",
            "system_lang_code": "en-US",
            "lang_pack": "tdesktop",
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

    if "created_at" not in profile:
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
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_session_metadata(
    session_path: str | Path,
    *,
    default_api_id: int,
    default_api_hash: str,
) -> dict[str, Any]:
    path = session_json_path(session_path)
    raw = load_metadata_file(path) if path.exists() else {}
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
    path.write_text(json.dumps(serialize_session_metadata(normalized), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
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
