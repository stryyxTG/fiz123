# Architecture Notes

This project is a Telegram shop bot built on aiogram and Telethon. The current runtime entry point is `bot.py`, which imports `shopbot.app:main`.

## Main Modules

- `shopbot/app.py` - aiogram dispatcher setup and most bot handlers. This is the main refactoring target because it currently contains many unrelated workflows.
- `shopbot/db.py` - SQLite schema, migrations, and data access helpers. This should eventually be split by domain.
- `shopbot/keyboards.py` - inline keyboard builders.
- `shopbot/states.py` - FSM state definitions.
- `shopbot/session_flow.py` - Telegram login/session lifecycle used by product upload flows.
- `shopbot/session_metadata.py` - session JSON metadata helpers.
- `shopbot/resell/refresher.py` - session refresh/re-authorization flow for resale uploads.
- `shopbot/resell/twofa.py` - configured resale 2FA application and verification.

## Refactoring Order

1. Extract new code into small domain modules instead of adding more helpers to `app.py`.
2. Move resale handlers from `app.py` into `shopbot/resell/handlers.py`, keeping callbacks and FSM behavior unchanged.
3. Move product upload and purchase handlers into separate modules after resale is stable.
4. Split `db.py` into schema/migrations plus domain repositories only after handlers no longer import dozens of DB helpers directly.
5. Keep each step behavior-preserving and run `python tools/check_project_health.py` after every change.

## Health Check

Run:

```powershell
python tools\check_project_health.py
```

The check compiles Python files, detects common mojibake markers, duplicate dependency declarations, and warns about very large modules.

## Runtime Files

Runtime state, logs, sessions, local config, and virtualenv folders are ignored by `.gitignore`. Source changes should stay in `shopbot/`, `tools/`, and docs.
