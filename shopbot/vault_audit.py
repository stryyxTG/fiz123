"""Persistent event queue. Channel failures never undo completed user actions."""
import asyncio
import html
import json
import logging

from aiogram.exceptions import TelegramRetryAfter
from . import vault_db as db

LABELS = {
    'number_allocated': 'Номер закреплён за пользователем',
    'code': 'Получение кода', 'session': 'Скачивание session + JSON',
    'tdata': 'Скачивание tdata', 'end': 'Завершение сессии бота',
    'open': 'Открытие карточки номера', 'access_granted': 'Предоставлен доступ',
    'access_denied': 'Доступ отклонён', 'take': 'Запрос номера',
    'download_all': 'Скачивание всего хранилища',
    'admin_added': 'Добавлен администратор', 'admin_removed': 'Удалён администратор',
    'access_revoked': 'Отозван доступ', 'account_import': 'Добавление аккаунта',
    'scan': 'Скан номеров', 'broadcast': 'Рассылка', 'proxy_changed': 'Изменение прокси',
    'button': 'Нажатие кнопки', 'input': 'Ввод данных', 'start': 'Запуск /start',
}
STATUS = {'success':'Успешно', 'error':'Ошибка', 'denied':'Отказ',
          'requested':'Запрошено', 'empty':'Свободных номеров нет', 'cooldown':'Слишком частый запрос',
          'duplicate':'Дубликат', 'invalid':'Не принят', 'completed':'Обработано'}

def record(user, action, status='success', account=None, **details):
    return db.audit(user.id, getattr(user, 'username', '') or '', action, status, account, **details)

def format_event(event):
    esc = lambda value: html.escape(str(value))
    username = '@'+event['username'] if event['username'] else 'без username'
    text = (f'<b>#{event["event_id"]} · {esc(LABELS.get(event["action"], event["action"]))}</b>\n'
            f'Время (UTC): {esc(event["created_at"])}\n'
            f'Кто: {esc(username)} · <code>{event["actor_id"]}</code>\n'
            f'Результат: {esc(STATUS.get(event["status"],event["status"]))}')
    if event['account_id'] is not None:
        text += f'\nАккаунт: <code>+{esc(event["phone"] or "—")}</code> · ID {event["account_id"]}'
    details = json.loads(event['details'])
    for key, value in details.items():
        text += f'\n{esc(key)}: {esc(str(value)[:200])}'
    return text

async def deliver_pending(bot, channel_id):
    """At-least-once delivery: event IDs allow identifying a retry after a crash."""
    delay = 1
    for event in db.pending_audit():
        try:
            await bot.send_message(channel_id, format_event(event), parse_mode='HTML')
        except TelegramRetryAfter as exc:
            return max(1, exc.retry_after)
        except Exception as exc:
            # Store no exception text: API errors may contain request secrets.
            logging.warning('Audit channel delivery failed | event=%s | error=%s', event['event_id'], type(exc).__name__)
            return 30
        db.audit_delivered(event['event_id'])
        await asyncio.sleep(.05)
    return delay

async def watcher(bot, channel_id):
    while True:
        try:
            delay = await deliver_pending(bot, channel_id)
        except Exception as exc:
            logging.warning('Audit queue failed | error=%s', type(exc).__name__)
            delay = 30
        await asyncio.sleep(delay)
