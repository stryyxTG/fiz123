from __future__ import annotations

import json
import re
import shutil
import zipfile
from threading import RLock
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..paths import ROOT_DIR


RESELL_STORAGE_DIR = ROOT_DIR / "data" / "resell_storage"
RESELL_STORAGE_DIR.mkdir(parents=True, exist_ok=True)
RESELL_STORAGE_INDEX_PATH = RESELL_STORAGE_DIR / "index.json"
RESELL_STORAGE_INDEX_LOCK = RLock()


def load_resell_storage_index() -> dict:
    with RESELL_STORAGE_INDEX_LOCK:
        try:
            payload = json.loads(RESELL_STORAGE_INDEX_PATH.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {"archives": {}}
        if not isinstance(payload, dict) or not isinstance(payload.get("archives"), dict):
            return {"archives": {}}
        return payload


def save_resell_storage_index(index: dict) -> None:
    with RESELL_STORAGE_INDEX_LOCK:
        temporary_path = RESELL_STORAGE_INDEX_PATH.with_suffix(".tmp")
        temporary_path.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary_path.replace(RESELL_STORAGE_INDEX_PATH)


def resell_seller_name(user) -> str:
    return f"@{user.username}" if user.username else (user.full_name or str(user.id))


def _money(value: float | int | None) -> float:
    try:
        result = round(float(value or 0.0), 8)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if abs(result) < 0.000001 else result


def _safe_folder_name(value: object) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(value or "unknown")).strip("._")
    return cleaned or "unknown"


def _unique_child_path(directory: Path, filename: str) -> Path:
    clean_name = Path(filename).name or "account"
    candidate = directory / clean_name
    if not candidate.exists():
        return candidate
    stem = Path(clean_name).stem or "account"
    suffix = Path(clean_name).suffix
    counter = 2
    while True:
        candidate = directory / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def _seller_folder(seller_user) -> Path:
    folder = RESELL_STORAGE_DIR / _safe_folder_name(getattr(seller_user, "id", "unknown"))
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _stored_member_names(result_archive: str | Path, seller_folder: Path, storage_prefix: str) -> list[str]:
    stored_names: list[str] = []
    with zipfile.ZipFile(result_archive, "r") as archive:
        for item in archive.infolist():
            if item.is_dir():
                continue
            suffix = Path(item.filename).suffix.lower()
            if suffix not in {".session", ".json"}:
                continue
            base_name = Path(item.filename).name or f"{storage_prefix}{suffix}"
            target = _unique_child_path(seller_folder, base_name)
            target.write_bytes(archive.read(item))
            stored_names.append(target.name)
    return stored_names


def store_resell_archive(
    result_archive: str | Path,
    seller_user,
    *,
    source: str = "sessions",
    department_id: int | None = None,
    department_title: str = "",
    account_count: int = 1,
    unit_price: float = 0.0,
    hold_amount: float | None = None,
) -> str:
    storage_name = f"{datetime.now(timezone.utc):%Y%m%d%H%M%S}_{uuid.uuid4().hex[:8]}.zip"
    seller_folder = _seller_folder(seller_user)
    stored_files = _stored_member_names(result_archive, seller_folder, Path(storage_name).stem)
    clean_count = max(0, int(account_count or 0))
    clean_unit_price = _money(unit_price)
    clean_hold_amount = _money(clean_count * clean_unit_price if hold_amount is None else hold_amount)
    payout_status = "hold" if clean_hold_amount > 0 else "none"
    seller_username = getattr(seller_user, "username", None) or ""
    seller_full_name = getattr(seller_user, "full_name", None) or getattr(seller_user, "first_name", None) or ""
    with RESELL_STORAGE_INDEX_LOCK:
        storage_index = load_resell_storage_index()
        storage_index["archives"][storage_name] = {
            "seller_id": seller_user.id,
            "seller_username": seller_username,
            "seller_full_name": seller_full_name,
            "seller_name": resell_seller_name(seller_user),
            "seller_dir": seller_folder.name,
            "files": stored_files,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": "code" if source == "code" else "sessions",
            "department_id": department_id,
            "department_title": department_title or "",
            "account_count": clean_count,
            "unit_price": clean_unit_price,
            "hold_amount": clean_hold_amount,
            "payout_status": payout_status,
            "paid_at": None,
            "paid_by": None,
        }
        save_resell_storage_index(storage_index)
    return storage_name
