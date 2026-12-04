# Хранилище Telegram-номеров

Бот на aiogram 3 и Telethon: добавление аккаунтов, выдача номеров, получение кодов, скачивание session + JSON и tdata, история и статистика. Доступ пользователей — по одноразовому паролю из админки.

## Настройка

Требуется Python 3.11.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item config.example.env config.local.env
```

Заполните config.local.env:

```env
BOT_TOKEN=YOUR_BOT_TOKEN
ADMIN_IDS=123456789,987654321
API_ID=2040
API_HASH=YOUR_API_HASH
LOG_CHANNEL_ID=-1001234567890
```

Альтернатива — config.local.json по образцу config.example.json. Если существуют оба файла, используется ENV. Реальные конфиги не входят в Git. API ID и API hash должны составлять действительную пару; экспорт tdata требует совместимой Desktop-сессии.

Параметр канала логов сохранён в настройках; отправка событий в канал пока не подключена.

```powershell
python start.py
```

Администраторы из ADMIN_IDS входят без пароля. После предоставления доступа новому пользователю пароль автоматически меняется.

## Структура и данные

- shopbot/vault_app.py — новый бот.
- shopbot/vault_config.py — минимальные настройки.
- shopbot/vault_db.py — доступ, хранилище и выдача.
- data/vault.db — база нового бота.
- data/vault_sessions/ — файлы аккаунтов.

Старые модули магазина сохранены как основа Telegram-операций. Обработчики магазина при запуске не подключаются. Старые аккаунты автоматически не импортируются. Подробности: [docs/VAULT.md](docs/VAULT.md).

## Проверки

```powershell
python -m unittest discover -s tests -p "test_vault*.py"
python tools/check_project_health.py
```

Тесты хранилища выполняются без соединения с Telegram. Реальные конфиги, базы, логи и сессии исключены через .gitignore.
