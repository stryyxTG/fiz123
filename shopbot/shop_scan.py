"""Deep shop scan sharing the single-account verification routine."""
import asyncio
import logging
import weakref
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from .freeze_check import validate_identity

_locks = weakref.WeakKeyDictionary()
logger = logging.getLogger(__name__)
SCAN_PARALLEL = 3


async def scan_results(products, verify, interval):
    """Check one group at a time and return results in catalog order."""
    for start in range(0, len(products), SCAN_PARALLEL):
        batch = products[start:start + SCAN_PARALLEL]
        results = await asyncio.gather(
            *(verify(product['product_id']) for product in batch),
            return_exceptions=True,
        )
        for product, result in zip(batch, results):
            yield product, result
        if start + len(batch) < len(products):
            await asyncio.sleep(interval)


async def mark_dead_if_unchanged(get_db_conn, product):
    """Do not overwrite a sale, removal or reassignment made during verification."""
    if product['status'] not in {'available', 'waiting_code', 'verifying'}:
        return False
    async with get_db_conn() as db:
        cursor = await db.execute(
            """UPDATE products SET status = 'dead'
               WHERE product_id = ? AND status = ?
                 AND sold_to IS ? AND session_path IS ?
                 AND telegram_id IS ? AND phone IS ?""",
            tuple(product[key] for key in (
                'product_id', 'status', 'sold_to', 'session_path', 'telegram_id', 'phone'
            )),
        )
        await db.commit()
        return cursor.rowcount == 1


async def run_deep_scan(ns, query, state):
    await ns['ensure_known_user'](query)
    if not ns['is_admin'](query.from_user.id): return
    lock = _locks.setdefault(asyncio.get_running_loop(),asyncio.Lock())
    if lock.locked():
        await ns['safe_callback_answer'](query,'Проверка уже выполняется. Дождитесь завершения.',show_alert=True)
        return
    async with lock:
        await ns['safe_callback_answer'](query,'Запускаю проверку.')
        data=await state.get_data()
        interval=ns['normalize_scan_interval'](data.get('scan_interval'))
        limit=ns['normalize_scan_limit'](data.get('scan_limit'))
        _,selected_ids,countries,available,label=await ns['get_scan_country_scope'](state)
        effective=available if limit<=0 else min(limit,available)
        if effective<=0:
            await ns['safe_edit'](query.message,'Нет доступных товаров для проверки.')
            return
        products=await ns['list_available_products_for_countries'](countries,limit=effective) if countries else await ns['list_products'](status='available',limit=effective)
        errors={}; counts={'active':0,'frozen':0,'invalid':0,'unknown':0,'mismatch':0}; seen=set()
        await ns['safe_edit'](
            query.message, f'<b>Глубокая проверка</b> · 0/{len(products)}\nПараллельных проверок: до {SCAN_PARALLEL}'
        )
        completed = 0
        async for product, checked in scan_results(products, ns['session_manager'].verify_account_alive, interval):
            pid=product['product_id']
            category=None
            try:
                if isinstance(checked, BaseException):
                    raise checked
                result=validate_identity(checked,dict(product))
                identity=result.get('user_id')
                if identity and identity in seen:
                    result={**result,'alive':False,'fatal':False,'freeze_status':'unknown','identity_mismatch':True,
                            'error':'Эта авторизация уже встречалась в другой карточке текущего скана. Проверьте соответствие session-файлов.'}
                if identity: seen.add(identity)
                if result.get('identity_mismatch'):
                    category='mismatch'
                elif result.get('alive') and result.get('freeze_status')=='active':
                    category='active'
                elif result.get('freeze_status')=='frozen':
                    category='frozen'
                elif result.get('fatal'):
                    category='invalid'
                else: category='unknown'
                counts[category]+=1
                logger.info('Deep scan result | product=%s | category=%s | since=%s | source=%s',
                            pid,category,result.get('freeze_since'),result.get('freeze_source','unknown'))
                if category!='active':
                    reason=result.get('error') or 'Проверка не завершена; отсутствие заморозки не подтверждено.'
                    errors[pid]=f'{reason}\nФактический ID: {identity or "—"}; номер: {result.get("phone") or "—"}'
                    # Classification never performs log_out or file removal. Only confirmed
                    # failures may change availability; unknown/mismatched records stay intact.
                    if category in {'frozen','invalid'}:
                        changed = await ns['mark_product_dead_after_failed_check'](product,reason,f'Глубокая проверка администратором {query.from_user.id}')
                        if not changed:
                            errors[pid] += '\nКарточка изменилась во время проверки. Статус не перезаписан.'
            except Exception as exc:
                if category is None:
                    counts['unknown']+=1
                    errors[pid]=f'Проверка не завершена ({type(exc).__name__}).'
                else:
                    errors[pid] = errors.get(pid, category) + f'\nОшибка обработки результата ({type(exc).__name__}). Проверьте статус в базе.'
                logger.error('Deep scan item failed | product=%s | error_type=%s',pid,type(exc).__name__)
            completed += 1
            if completed % SCAN_PARALLEL == 0 and completed < len(products):
                await ns['safe_edit'](query.message,
                    f'<b>Глубокая проверка</b> · {completed}/{len(products)}\n'
                    f'Без мороза: {counts["active"]} · Мороз: {counts["frozen"]}\n'
                    f'Не подтверждено: {counts["unknown"]} · Несовпадений: {counts["mismatch"]}')
        await state.update_data(last_scan_errors=errors,scan_interval=interval,scan_limit=limit,scan_country_ids=sorted(selected_ids))
        rows=[]
        if errors: rows.append([InlineKeyboardButton(text='Посмотреть ошибки',callback_data='admin_scan_failed_list')])
        rows.append([InlineKeyboardButton(text='В админку',callback_data='admin_home')])
        await ns['safe_edit'](query.message,
            f'<b>Проверка завершена</b>\nПроверено: {len(products)}\nБез мороза: {counts["active"]}\n'
            f'Заморожены: {counts["frozen"]}\nНевалидны: {counts["invalid"]}\n'
            f'Не подтверждено: {counts["unknown"]}\nНесовпадений карточек: {counts["mismatch"]}\nФайлы аккаунтов сохранены.',
            InlineKeyboardMarkup(inline_keyboard=rows))
