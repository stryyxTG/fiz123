from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECK_SUFFIXES = {".py", ".md", ".json", ".txt"}
SKIP_DIRS = {".git", ".venv", "__pycache__", "logs", "data", "refreshed_sessions", "sessions", "users"}
QUESTION_RUN = re.compile(r"\?{3,}")
MOJIBAKE_TOKENS = (
    "\u0420\u2019", "\u0420\u045F", "\u0420\u040F", "\u0420\u045A", "\u0420\u045C",
    "\u0420\u0491", "\u0420\u0451", "\u0420\u0406", "\u0420\u045E", "\u0420\u00B0",
    "\u0421\u2039", "\u0421\u040A", "\u0421\u201A", "\u0421\u0402", "\u0421\u0453",
    "\u0440\u045F", "\u0432\u045A", "\u0432\u045C", "\u0432\u0459", "\u00D0", "\u00D1",
)


def iter_files():
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        rel_parts = set(path.relative_to(ROOT).parts[:-1])
        if rel_parts & SKIP_DIRS:
            continue
        if path.suffix.lower() in CHECK_SUFFIXES:
            yield path


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    hits: list[tuple[Path, int, str]] = []
    for path in iter_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for line_no, line in enumerate(text.splitlines(), 1):
            if QUESTION_RUN.search(line) or any(token in line for token in MOJIBAKE_TOKENS):
                hits.append((path, line_no, line.strip()[:220]))
    if hits:
        print("Found suspicious mojibake:")
        for path, line_no, line in hits:
            print(f"{path.relative_to(ROOT)}:{line_no}: {line}")
        return 1
    print("No suspicious mojibake found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
