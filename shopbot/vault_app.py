"""Number vault runtime. Reuses the shop's Telegram session lifecycle."""
import asyncio
import html
import inspect
import json
import logging
import shutil
import tempfile
import time
import uuid
import zipfile
from contextlib import suppress
from pathlib import Path

from aiogram import Bot, Dispatcher, F, BaseMiddleware
from aiogram.filters import CommandStart
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, FSInputFile
from . import vault_db as db
from .vault_audit import record, watcher as audit_watcher
from .vault_config import load_settings
from .paths import DATA_DIR, RUNTIME_DIR
from .session_flow import ShopSessionManager, format_freeze_error
from .session_metadata import load_session_metadata, write_session_metadata
from .session_metadata import snapshot_session, resolve_case_insensitive
from .session_guard import session_guard
from .proxy_store import load_global_proxy, save_global_proxy
from .proxy_utils import parse_proxy_input, format_proxy_summary

dp = Dispatcher(events_isolation=SimpleEventIsolation())
settings = None
manager = None
FILES = DATA_DIR / 'vault_sessions'
cooldowns = {}
locks = {}
scan_lock = asyncio.Lock()

class Flow(StatesGroup):
    password = State()
    files = State()
    phone = State()
    code = State()
    twofa = State()
    proxy = State()
    search = State()
    broadcast = State()
    admin_id = State()

def esc(value):
    return html.escape(str(value or '—'))

def metadata(path):
    return load_session_metadata(path, default_api_id=settings.api_id, default_api_hash=settings.api_hash)

def admin(uid):
    return uid == owner_id() or uid in db.admin_list() or (not db.admins_initialized() and uid in settings.admin_ids)

def owner_id():
    return getattr(settings, 'primary_admin_id', 0) or next(iter(settings.admin_ids))

def kb(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t,callback_data=c) for t,c in row] for row in rows])

def home(uid):
    rows = [[('Получить номер','take')],[('Мои номера','list:mine:0')],[('Статистика','stats')]]
    if admin(uid): rows.append([('Админка','admin')])
    return kb(rows)

def admin_kb(uid=None):
    rows = [[('Добавить аккаунты','add')],[('Номера в хранилище','list:stock:0')],
      [('Статистика','admin_stats')],[('Прокси','proxy')],[('Поиск номера','search')],
      [('Пользователи с доступом','users:0')],[('Получить пароль','password')],
      [('История выдачи','list:history:0')],[('Скан номеров','scan')],
      [('Рассылка','broadcast')],[('Главное меню','home')]]
    if uid == owner_id(): rows.insert(-1, [('Администраторы','admins:0')])
    return kb(rows)

async def screen(q, text, markup=None):
    try:
        await q.message.edit_text(text,reply_markup=markup or kb([[('Главное меню','home')]]),parse_mode='HTML')
    except TelegramBadRequest as exc:
        if 'message is not modified' not in str(exc).lower():
            raise

async def clear_flow(state):
    data = await state.get_data()
    folder = data.get('folder')
    if folder:
        target = Path(folder).resolve()
        # Only upload folders created by this runtime may be recursively removed.
        if target.parent == RUNTIME_DIR.resolve() and target.name.startswith('vault_upload_') and target.exists():
            shutil.rmtree(target)
    await state.clear()

class Access(BaseMiddleware):
    async def __call__(self, handler, event, data):
        obj = event.message or event.callback_query
        if not obj or not obj.from_user:
            return
        uid = obj.from_user.id
        chat = obj.chat if event.message else obj.message.chat
        if chat.type != 'private':
            return
        if admin(uid) or db.has_access(uid):
            return await handler(event,data)
        if event.callback_query:
            record(obj.from_user, 'access_denied', 'denied')
            await obj.answer('Сначала введите пароль в личном чате.',show_alert=True)
            return
        if obj.text and not obj.text.startswith('/'):
            elapsed = time.monotonic()-cooldowns.get(uid,0)
            if elapsed < 3:
                return
            cooldowns[uid] = time.monotonic()
            if db.grant(uid,obj.from_user.username,obj.text.strip()):
                record(obj.from_user, 'access_granted')
                await obj.answer('Доступ открыт.',reply_markup=home(uid))
                return
            record(obj.from_user, 'access_denied', 'denied')
        await obj.answer('Для доступа введите пароль, полученный у администратора.')

class AuditActions(BaseMiddleware):
    async def __call__(self, handler, event, data):
        obj = event.message or event.callback_query
        if not obj or not obj.from_user: return
        # Record action identifiers, never message text (passwords, codes, proxies).
        if event.callback_query:
            verb = (obj.data or '').split(':')[0]
            known = {'home','take','stats','list','open','code','session','tdata','end_ask','end',
                     'admin','admins','admin_add','admin_remove','password','users','user','revoke',
                     'add','add_phone','add_files','files_done','download_all','proxy','search','broadcast','scan'}
            record(obj.from_user, 'button', 'requested', button=verb if verb in known else 'unknown')
        else:
            state = data.get('state')
            phase = await state.get_state() if state else None
            record(obj.from_user, 'input', 'requested', stage=phase or 'menu')
        return await handler(event, data)

@dp.message(CommandStart())
async def start(m, state: FSMContext):
    await clear_flow(state)
    await manager.cleanup(m.from_user.id)
    await m.answer('Хранилище номеров',reply_markup=home(m.from_user.id))

def account_text(a):
    return (f'<b>+{esc(a["phone"])}</b>\n'
      f'Получатель: {esc(a.get("username"))} · <code>{esc(a["owner_id"])}</code>\n'
      f'Выдан: {esc(a["issued_at"])}\n'
      f'Код: {"да" if a["code_at"] else "нет"} · session: {"да" if a["session_at"] else "нет"} · '
      f'tdata: {"да" if a["tdata_at"] else "нет"}\n'
      f'Сессия бота завершена: {"да" if a["terminated_at"] else "нет"}')

async def card(q, a):
    rows = []
    if not a['terminated_at']:
        rows = [[('Получить код',f'code:{a["id"]}')], [('Session + JSON',f'session:{a["id"]}')],
                [('Tdata',f'tdata:{a["id"]}')],[('Завершить сессию бота',f'end_ask:{a["id"]}')]]
    rows.append([('Главное меню','home')])
    await screen(q, account_text(a),kb(rows))

def zip_accounts(accounts, path):
    with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
        count = 0
        for a in accounts:
            source = Path(a['session_path'])
            if not source.exists(): continue
            z.write(source,a['phone']+'.session')
            meta = metadata(source)
            z.writestr(a['phone']+'.json',json.dumps(meta,ensure_ascii=False,indent=2))
            count += 1
    if not count: raise ValueError('Нет доступных файлов сессий.')

async def export_accounts(accounts, path):
    """Export stable snapshots, not SQLite files that another client may be writing."""
    with tempfile.TemporaryDirectory(dir=RUNTIME_DIR) as temp:
        snapshots = []
        for account in accounts:
            source = Path(account['session_path'])
            async with session_guard(source):
                if not source.exists():
                    continue
                snapshot = Path(temp)/(str(account['id'])+'.session')
                await snapshot_session(source,snapshot)
                write_session_metadata(snapshot,metadata(source),default_api_id=settings.api_id,default_api_hash=settings.api_hash)
                snapshots.append({**account, 'session_path':str(snapshot)})
        await asyncio.to_thread(zip_accounts,snapshots,path)
        return snapshots

async def tdata_archive(a, folder):
    # Same converter and current-session mode used by the shop, with a SQLite snapshot.
    from opentele2.api import UseCurrentSession
    from opentele2.tl import TelegramClient
    meta = metadata(a['session_path'])
    if int(meta.get('app_id') or meta.get('api_id') or settings.api_id) != 2040:
        raise ValueError('Tdata доступна только для сессий Telegram Desktop (API 2040).')
    snapshot = folder/'source.session'
    await snapshot_session(a['session_path'],snapshot)
    telegram_id = meta.get('user_id')
    if not telegram_id:
        raise ValueError('Не сохранён Telegram ID аккаунта. Сначала выполните проверку.')
    client = TelegramClient(str(snapshot),api_id=meta['api_id'],api_hash=meta['api_hash'],auto_post_login=False)
    client.UserId = int(telegram_id)
    async def offline_only(*args, **kwargs):
        raise RuntimeError('Конвертеру tdata запрещено выполнять сетевые подключения.')
    client.connect = offline_only
    try:
        desktop = await client.ToTDesktop(flag=UseCurrentSession)
        result = desktop.SaveTData(str(folder/'tdata'))
        if inspect.isawaitable(result): await result
    finally:
        await client.disconnect()
        client.session.close()
    path = folder/'tdata.zip'
    with zipfile.ZipFile(path,'w',zipfile.ZIP_DEFLATED) as z:
        for file in (folder/'tdata').rglob('*'):
            if file.is_file(): z.write(file,file.relative_to(folder))
    return path

async def locked_tdata_archive(account, folder):
    if not metadata(account['session_path']).get('user_id'):
        checked = await manager.verify_session_file_alive(account['session_path'])
        if not checked.get('alive') or not checked.get('user_id'):
            raise ValueError(checked.get('error') or 'Не удалось получить Telegram ID аккаунта.')
        async with session_guard(account['session_path']):
            write_session_metadata(account['session_path'], metadata(account['session_path']),
                                   default_api_id=settings.api_id,default_api_hash=settings.api_hash,
                                   extra={'user_id':checked['user_id']})
    async with session_guard(account['session_path']):
        return await tdata_archive(account,folder)

@dp.callback_query()
async def callback(q, state: FSMContext):
    await q.answer()
    uid, action = q.from_user.id, q.data
    # Every callback is checked independently; old shop callbacks are never routed.
    user_actions = {'home','take','stats','list','open','code','session','tdata','end_ask','end'}
    verb = action.split(':')[0]
    if verb not in user_actions and not admin(uid):
        record(q.from_user, 'access_denied', 'denied')
        return
    a = None
    try:
        if action in {'home','admin'}:
            await clear_flow(state); await manager.cleanup(uid)
            await screen(q,'Хранилище номеров' if action=='home' else 'Админка',home(uid) if action=='home' else admin_kb(uid))
        elif action == 'take':
            a = db.allocate(uid, getattr(q.from_user, 'username', ''))
            if a: await card(q,db.get(a['id']))
            else:
                record(q.from_user, 'take', 'empty')
                await screen(q,'Свободных номеров пока нет.')
        elif action in {'stats','admin_stats'}:
            await screen(q,'Выдано номеров:\n'+db.stats(None if action=='admin_stats' else uid))
        elif verb == 'list':
            _,kind,page = action.split(':'); page=int(page)
            if kind not in {'stock','history','mine'} or (kind!='mine' and not admin(uid)): return
            accounts = db.listing(kind,uid); chunk=accounts[page*15:(page+1)*15]
            rows = [[('+'+a['phone'],f'open:{a["id"]}')] for a in chunk]
            nav=[]
            if page: nav.append(('←',f'list:{kind}:{page-1}'))
            if len(accounts)>(page+1)*15: nav.append(('→',f'list:{kind}:{page+1}'))
            if nav: rows.append(nav)
            if kind=='stock': rows.append([('Скачать все','download_all')])
            rows.append([('Главное меню','home')])
            await screen(q,f'Номеров: {len(accounts)}',kb(rows))
        elif verb in {'open','code','session','tdata','end_ask','end'}:
            a=db.get(int(action.split(':')[1]))
            if not a or (a['owner_id']!=uid and not admin(uid)):
                record(q.from_user, verb, 'denied', a)
                return
            if verb=='open':
                await card(q,a)
                record(q.from_user, 'open', account=a)
                return
            if a['terminated_at']:
                record(q.from_user, verb, 'denied', a, reason='session_terminated')
                return await screen(q,'Сессия бота уже завершена.')
            async with locks.setdefault(a['id'],asyncio.Lock()):
                if db.get(a['id'])['terminated_at']:
                    record(q.from_user, verb, 'denied', a, reason='session_terminated')
                    return await screen(q,'Сессия бота уже завершена.')
                if verb=='code':
                    key=('code',uid,a['id'])
                    if time.monotonic()-cooldowns.get(key,0)<5:
                        record(q.from_user, 'code', 'cooldown', a)
                        return await q.message.answer('Повторный запрос кода доступен через 5 секунд.')
                    cooldowns[key]=time.monotonic()
                    code=await manager.fetch_code_from_session_path(a['session_path'])
                    await q.message.answer(esc(code),parse_mode='HTML'); db.event(a['id'],'code_at')
                    record(q.from_user, 'code', account=a)
                elif verb in {'session','tdata'}:
                    with tempfile.TemporaryDirectory(dir=RUNTIME_DIR) as temp:
                        folder=Path(temp); path=folder/'accounts.zip'
                        if verb=='session': await export_accounts([a],path)
                        else: path=await locked_tdata_archive(a,folder)
                        await q.message.answer_document(FSInputFile(path))
                    db.event(a['id'],'session_at' if verb=='session' else 'tdata_at')
                    record(q.from_user, verb, account=a)
                elif verb=='end_ask':
                    await screen(q,'Завершить эту авторизацию? Получение кода станет недоступно. Скачанные session и tdata используют ту же авторизацию и тоже перестанут работать. Другие самостоятельные входы в аккаунт не затрагиваются.',kb([[('Завершить',f'end:{a["id"]}')],[('Назад',f'open:{a["id"]}')]]))
                elif verb=='end':
                    if not await manager.logout_and_delete_session_path(a['session_path']): raise ValueError('Не удалось подтвердить завершение сессии.')
                    db.event(a['id'],'terminated_at')
                    record(q.from_user, 'end', account=a)
                    await card(q,db.get(a['id']))
        elif verb in {'admins','admin_add','admin_remove'}:
            if uid != owner_id(): return
            if verb == 'admin_add':
                await clear_flow(state)
                await state.set_state(Flow.admin_id)
                return await screen(q,'Отправьте Telegram ID нового администратора (числом).')
            if verb == 'admin_remove':
                target = int(action.split(':')[1])
                if target == owner_id(): return
                db.change_admin(target, False)
                record(q.from_user, 'admin_removed', target_id=target)
            page = max(0,int(action.split(':')[1])) if verb == 'admins' else 0
            admins = db.admin_list()
            rows = [[(f'Удалить {target}',f'admin_remove:{target}')] for target in admins[page*15:(page+1)*15] if target != owner_id()]
            if page: rows.append([('←',f'admins:{page-1}')])
            if len(admins) > (page+1)*15: rows.append([('→',f'admins:{page+1}')])
            rows.extend([[('Добавить администратора','admin_add')],[('Админка','admin')]])
            await screen(q,f'Главный администратор: {owner_id()}\nАдминистраторов: {len(admins)}',kb(rows))
        elif action=='password':
            await screen(q,'Пароль доступа:\n<code>'+esc(db.current_password())+'</code>\nПароль постоянный и не меняется после входа пользователей.')
        elif verb=='users':
            page=int(action.split(':')[1]); users=db.users(); rows=[]
            for u in users[page*15:(page+1)*15]:
                rows.append([(f'@{u["username"] or "—"} · {u["user_id"]}',f'user:{u["user_id"]}')])
            if page: rows.append([('←',f'users:{page-1}')])
            if len(users)>(page+1)*15: rows.append([('→',f'users:{page+1}')])
            rows.append([('Админка','admin')]); await screen(q,f'Пользователей с доступом: {len(users)}',kb(rows))
        elif verb=='user':
            target=int(action.split(':')[1]); await screen(q,f'ID: {target}',kb([[('Отозвать доступ',f'revoke:{target}')],[('Назад','users:0')]]))
        elif verb=='revoke':
            target = int(action.split(':')[1])
            db.revoke(target)
            record(q.from_user, 'access_revoked', target_id=target)
            await screen(q,'Доступ отозван.',admin_kb())
        elif action=='add':
            await clear_flow(state); await manager.cleanup(uid)
            await screen(q,'Добавить аккаунты',kb([[('По номеру + код','add_phone')],[('Session / JSON / ZIP','add_files')],[('Админка','admin')]]))
        elif action=='add_phone':
            await state.set_state(Flow.phone); await screen(q,'Отправьте номер телефона с кодом страны.')
        elif action=='add_files':
            await clear_flow(state)
            folder=RUNTIME_DIR/('vault_upload_'+uuid.uuid4().hex); folder.mkdir()
            await state.set_state(Flow.files); await state.update_data(folder=str(folder))
            await screen(q,'Отправляйте .session и .json либо ZIP с парами файлов. Затем нажмите «Готово».',kb([[('Готово','files_done')],[('Админка','admin')]]))
        elif action=='files_done':
            data=await state.get_data()
            if not data.get('folder'): return
            folder=Path(data['folder']); await state.clear()
            await screen(q,'Проверяю аккаунты…')
            results=[]
            try:
                paths = [path for path in folder.rglob('*') if path.is_file() and path.suffix.lower() == '.session']
                for path in paths:
                    try: results.append(await import_session(path, q.from_user))
                    except Exception as exc:
                        record(q.from_user, 'account_import', 'error', error_type=type(exc).__name__)
                        results.append(f'{path.name}: {exc}')
            finally: shutil.rmtree(folder)
            for offset in range(0,len(results),20): await q.message.answer('\n'.join(results[offset:offset+20])[:4000])
            await screen(q,'Загрузка завершена.',admin_kb())
        elif action=='download_all':
            accounts = db.listing()
            with tempfile.TemporaryDirectory(dir=RUNTIME_DIR) as temp:
                path=Path(temp)/'storage.zip'
                exported = await export_accounts(accounts,path)
                await q.message.answer_document(FSInputFile(path))
                for item in exported:
                    record(q.from_user, 'download_all', account=item)
        elif action=='proxy':
            await state.set_state(Flow.proxy)
            await screen(q,'Текущий прокси: '+esc(format_proxy_summary(load_global_proxy()))+'\nОтправьте новый прокси или «удалить».')
        elif action=='search':
            await state.set_state(Flow.search); await screen(q,'Отправьте номер или его часть.')
        elif action=='broadcast':
            await state.set_state(Flow.broadcast); await screen(q,'Отправьте сообщение для рассылки пользователям с доступом.')
        elif action=='scan':
            if scan_lock.locked():
                return await screen(q,'Сканирование уже выполняется. Дождитесь завершения.',admin_kb())
            async with scan_lock:
                await run_scan(q)
    except Exception as exc:
        record(q.from_user, verb if verb in user_actions else 'button', 'error', a, error_type=type(exc).__name__)
        logging.exception('Vault action failed: %s',verb)
        await q.message.answer('Ошибка: '+str(exc)[:1000])

async def run_scan(q):
    await screen(q,'Проверяю номера…')
    accounts=db.listing()+db.listing('history'); sem=asyncio.Semaphore(5)
    async def check(a):
        if a['terminated_at']: return {'status':'ended'}
        async with sem:
            try:
                result=await manager.verify_session_file_alive(a['session_path'])
            except Exception as exc:
                return {'status':'network','error_type':type(exc).__name__}
        if result.get('freeze_status') == 'frozen':
            return {'status':'frozen', 'freeze_since':result.get('freeze_since'),
                    'freeze_date':format_freeze_error(result)}
        if result.get('freeze_status') == 'unknown' and not result.get('fatal'):
            return {'status':'unknown'}
        return {'status':'alive' if result.get('alive') else ('invalid' if result.get('fatal') else 'network')}
    results=await asyncio.gather(*(check(a) for a in accounts))
    for item, result in zip(accounts, results):
        details = {key:value for key,value in result.items() if key != 'status'}
        record(q.from_user, 'scan', 'completed', item, result=result['status'], **details)
    statuses = [r['status'] for r in results]
    await screen(q,f'Живые: {statuses.count("alive")}\nЗаморожены: {statuses.count("frozen")}\nМороз не проверен: {statuses.count("unknown")}\nНевалидные: {statuses.count("invalid")}\nОшибки/нужна повторная проверка: {statuses.count("network")}\nЗавершены: {statuses.count("ended")}',admin_kb())
    frozen_lines = [f'+{item["phone"]}\n{result["freeze_date"]}'
                    for item,result in zip(accounts,results) if result['status']=='frozen']
    for offset in range(0,len(frozen_lines),10):
        await q.message.answer('\n\n'.join(frozen_lines[offset:offset+10]))

async def import_session(path, actor=None):
    path = resolve_case_insensitive(path)
    # Normalize and validate a private working copy before opening a Telegram client.
    with tempfile.TemporaryDirectory(dir=RUNTIME_DIR) as temp:
        prepared = Path(temp)/'account.session'
        async with session_guard(path):
            profile = metadata(path)
            await snapshot_session(path,prepared)
            write_session_metadata(prepared,profile,default_api_id=settings.api_id,default_api_hash=settings.api_hash)
        return await import_prepared_session(prepared, actor, path.name)

async def import_prepared_session(path, actor, source_name):
    result=await manager.verify_session_file_alive(path)
    if not result.get('alive'):
        frozen = result.get('freeze_status') == 'frozen'
        error = format_freeze_error(result) if frozen else result.get('error','ошибка проверки')
        if actor:
            details = {'freeze_since':result.get('freeze_since'), 'freeze_date':error} if frozen else {}
            record(actor, 'account_import', 'invalid', **details)
        return f'{source_name}: не принят — {error}'
    if result.get('freeze_status') == 'unknown':
        if actor: record(actor,'account_import','invalid',reason='freeze_status_unknown')
        return f'{source_name}: не принят — статус заморозки не подтверждён. Повторите проверку позже.'
    actual=Path(result.get('session_path') or path)
    phone=result.get('phone')
    destination=FILES/(uuid.uuid4().hex+'.session')
    try:
        async with session_guard(actual):
            await snapshot_session(actual,destination)
            write_session_metadata(destination,metadata(actual),default_api_id=settings.api_id,default_api_hash=settings.api_hash,
                                   extra={'phone':phone,'user_id':result.get('user_id')})
        if not db.add(phone,destination):
            if actor: record(actor, 'account_import', 'duplicate', phone=str(phone))
            destination.unlink(); destination.with_suffix('.json').unlink(missing_ok=True)
            return f'{phone}: уже в хранилище'
    except Exception:
        destination.unlink(missing_ok=True); destination.with_suffix('.json').unlink(missing_ok=True); raise
    if actor:
        added = next(item for item in db.listing() if item['session_path'] == str(destination))
        record(actor, 'account_import', account=added)
    note = ' (статус заморозки не удалось проверить)' if result.get('freeze_status') == 'unknown' else ''
    return f'{phone}: добавлен{note}'

def extract_upload(target, batch):
    with zipfile.ZipFile(target) as z:
        members=[i for i in z.infolist() if not i.is_dir() and Path(i.filename).suffix.lower() in {'.session','.json'}]
        if sum(i.file_size for i in members)>150*1024*1024 or len(members)>1000:
            raise ValueError('Слишком большой архив.')
        destinations=set()
        for item in members:
            dest=(batch/item.filename).resolve()
            if not dest.is_relative_to(batch.resolve()) or dest in destinations:
                raise ValueError('Недопустимый или повторный путь в ZIP.')
            destinations.add(dest)
        for item in members:
            dest=(batch/item.filename).resolve()
            dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(z.read(item))

@dp.message()
async def message(m, state: FSMContext):
    if not admin(m.from_user.id):
        return await m.answer('Выберите действие.',reply_markup=home(m.from_user.id))
    current=await state.get_state(); uid=m.from_user.id
    try:
        if current==Flow.admin_id.state:
            if uid != owner_id(): return
            text = (m.text or '').strip()
            if not text.isascii() or not text.isdigit() or int(text) <= 0:
                return await m.answer('Введите положительный Telegram ID числом.')
            db.change_admin(int(text), True)
            record(m.from_user, 'admin_added', target_id=int(text))
            await state.clear()
            await m.answer('Администратор добавлен.',reply_markup=admin_kb(uid))
        elif current==Flow.files.state:
            if not m.document: return await m.answer('Отправьте файл session, json или ZIP.')
            if m.document.file_size and m.document.file_size>45*1024*1024: raise ValueError('Файл больше 45 МБ.')
            folder=Path((await state.get_data())['folder'])
            name=Path(m.document.file_name or '').name
            if Path(name).suffix.lower() not in {'.session','.json','.zip'}: raise ValueError('Нужен session, json или ZIP.')
            target=folder/name
            if target.exists(): raise ValueError('Файл с таким именем уже загружен.')
            await m.bot.download(m.document,destination=target)
            if target.suffix.lower()=='.zip':
                batch=folder/uuid.uuid4().hex; batch.mkdir()
                try:
                    await asyncio.to_thread(extract_upload, target, batch)
                except Exception:
                    shutil.rmtree(batch)
                    target.unlink(missing_ok=True)
                    raise
            await m.answer('Файл принят. Загрузите остальные или нажмите «Готово».')
        elif current==Flow.phone.state:
            await manager.send_code(uid,m.text or '')
            await state.set_state(Flow.code); await m.answer('Введите код Telegram.')
        elif current in {Flow.code.state,Flow.twofa.state}:
            if current==Flow.code.state:
                result=await manager.submit_code(uid,m.text or '')
                if not result.get('ok'): return await m.answer('Неверный код. Повторите ввод.')
                if result.get('need_password'):
                    await state.set_state(Flow.twofa); return await m.answer('Введите пароль 2FA.')
            else: await manager.submit_password(uid,m.text or '')
            flow=manager.get(uid)
            await flow.client.disconnect()
            try: result=await import_session(Path(str(flow.temp_session_base)+'.session'), m.from_user)
            finally: await manager.cleanup(uid)
            await state.clear(); await m.answer(result,reply_markup=admin_kb())
        elif current==Flow.proxy.state:
            value=(m.text or '').strip()
            save_global_proxy(None if value.lower()=='удалить' else parse_proxy_input(value))
            record(m.from_user, 'proxy_changed', mode='deleted' if value.lower()=='удалить' else 'updated')
            await state.clear(); await m.answer('Прокси сохранён.',reply_markup=admin_kb())
        elif current==Flow.search.state:
            needle=''.join(c for c in (m.text or '') if c.isdigit())
            if not needle: raise ValueError('Введите цифры номера.')
            matches=[a for a in db.listing()+db.listing('history') if needle in a['phone']]
            await state.clear()
            for offset in range(0,len(matches),15):
                await m.answer('Найденные номера',reply_markup=kb([[('+'+a['phone'],f'open:{a["id"]}')] for a in matches[offset:offset+15]]))
            if not matches: await m.answer('Ничего не найдено.',reply_markup=admin_kb())
        elif current==Flow.broadcast.state:
            await state.clear(); good=bad=0
            for user in db.users():
                try:
                    await m.bot.copy_message(user['user_id'],m.chat.id,m.message_id); good+=1
                except Exception: bad+=1
                await asyncio.sleep(.05)
            await m.answer(f'Доставлено: {good}. Ошибок: {bad}.',reply_markup=admin_kb())
            record(m.from_user, 'broadcast', delivered=good, failed=bad)
        else: await m.answer('Выберите действие.',reply_markup=home(uid))
    except Exception as exc:
        record(m.from_user, 'input', 'error', stage=current, error_type=type(exc).__name__)
        logging.exception('Vault input failed')
        await m.answer('Ошибка: '+str(exc)[:1000])

async def main_async():
    global settings, manager
    settings=load_settings(); manager=ShopSessionManager(settings)
    FILES.mkdir(parents=True,exist_ok=True); db.init()
    if settings.access_password:
        db.set_password(settings.access_password)
    db.init_admins(settings.admin_ids, owner_id())
    dp.update.outer_middleware(Access())
    dp.update.outer_middleware(AuditActions())
    async with Bot(settings.bot_token) as bot:
        log_task = asyncio.create_task(audit_watcher(bot, settings.log_channel_id)) if settings.log_channel_id else None
        try: await dp.start_polling(bot)
        finally:
            if log_task:
                log_task.cancel()
                with suppress(asyncio.CancelledError): await log_task
            for uid in list(manager.active): await manager.cleanup(uid)

def main():
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main_async())
