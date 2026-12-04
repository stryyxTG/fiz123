from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SKIP_PARTS = {".git", ".venv", "__pycache__", "data", "logs"}


def main() -> None:
    checked = 0
    failures: list[str] = []
    for path in sorted(ROOT.rglob("*.py")):
        if any(part in SKIP_PARTS for part in path.parts):
            continue
        relative = path.relative_to(ROOT)
        try:
            source = path.read_text(encoding="utf-8-sig")
            ast.parse(source, filename=str(relative), feature_version=(3, 11))
        except (OSError, UnicodeError, SyntaxError) as error:
            failures.append(f"{relative}: {error}")
        checked += 1

    if failures:
        raise SystemExit("Python 3.11 compatibility errors:\n" + "\n".join(failures))
    print(f"Python 3.11 compatibility OK: {checked} files")


if __name__ == "__main__":
    main()
