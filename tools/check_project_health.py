from __future__ import annotations

import py_compile
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY_FILES = sorted((ROOT / "shopbot").rglob("*.py")) + [ROOT / "bot.py", ROOT / "start.py"]
MOJIBAKE_MARKERS = ("\u0420\u0452", "\u0420\u045f", "\u0420\u0406", "\u0420\u00b5", "\u0432\u045a", "\u0432\u045c", "\ufffd")
LARGE_FILE_LIMIT = 1000


def rel(path: Path) -> str:
    return str(path.relative_to(ROOT)).replace("\\", "/")


def check_compile() -> list[str]:
    errors: list[str] = []
    for path in PY_FILES:
        if not path.exists():
            continue
        try:
            py_compile.compile(str(path), doraise=True)
        except Exception as exc:
            errors.append(f"compile: {rel(path)}: {exc}")
    return errors


def check_mojibake() -> list[str]:
    errors: list[str] = []
    for path in PY_FILES:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for lineno, line in enumerate(text.splitlines(), 1):
            if any(marker in line for marker in MOJIBAKE_MARKERS):
                errors.append(f"mojibake: {rel(path)}:{lineno}")
                break
    return errors


def check_large_files() -> list[str]:
    warnings: list[str] = []
    for path in PY_FILES:
        if not path.exists():
            continue
        line_count = path.read_text(encoding="utf-8", errors="replace").count("\n") + 1
        if line_count > LARGE_FILE_LIMIT:
            warnings.append(f"large: {rel(path)} has {line_count} lines")
    return warnings


def check_requirements() -> list[str]:
    errors: list[str] = []
    req = ROOT / "shopbot" / "requirements.txt"
    if not req.exists():
        return errors
    names: dict[str, int] = {}
    for lineno, raw in enumerate(req.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name = line.split("==")[0].split(">=")[0].split("<=")[0].split("<")[0].split(">")[0].split("[")[0].lower()
        if name in names:
            errors.append(f"requirements: duplicate {name!r} at lines {names[name]} and {lineno}")
        names[name] = lineno
    return errors


def main() -> int:
    errors = check_compile() + check_mojibake() + check_requirements()
    warnings = check_large_files()
    for item in warnings:
        print(f"WARN {item}")
    for item in errors:
        print(f"FAIL {item}")
    if errors:
        print(f"Project health failed: {len(errors)} issue(s), {len(warnings)} warning(s)")
        return 1
    print(f"Project health ok: {len(warnings)} warning(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
