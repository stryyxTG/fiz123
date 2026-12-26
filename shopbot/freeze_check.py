"""Shared, fail-closed freeze classification for shop and vault checks."""
import logging
import math
from datetime import datetime, timedelta, timezone
from telethon import functions, types

logger = logging.getLogger(__name__)

_FROZEN_NAMES = {'FrozenMethodInvalidError', 'FrozenParticipantMissingError'}
_FROZEN_CODES = {'FROZEN_METHOD_INVALID', 'FROZEN_PARTICIPANT_MISSING'}
DISPLAY_ZONE = timezone(timedelta(hours=5))


def is_frozen_rpc_error(exc):
    """A mention in a path, proxy error or quoted traceback is not an RPC code."""
    if type(exc).__name__ in _FROZEN_NAMES:
        return True
    marker = getattr(exc, 'message', None)
    if marker is None and type(exc) is RuntimeError:
        marker = str(exc)
    return isinstance(marker, str) and marker.strip().upper() in _FROZEN_CODES


def _timestamp(raw):
    if isinstance(raw, bool):
        raise ValueError
    if isinstance(raw, str):
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 12:
            raise ValueError
        raw = int(raw)
    if isinstance(raw, float) and math.isfinite(raw) and raw.is_integer():
        raw = int(raw)
    if not isinstance(raw, int) or raw < 0:
        raise ValueError
    if raw:
        datetime.fromtimestamp(raw, DISPLAY_ZONE)
    return raw


def _date(stamp):
    return datetime.fromtimestamp(stamp, DISPLAY_ZONE).strftime('%d.%m.%Y %H:%M:%S (UTC+5)')


def validate_identity(result, expected):
    result=dict(result)
    actual_id=result.get('user_id')
    actual_phone=''.join(c for c in str(result.get('phone') or '') if c.isdigit())
    expected_phone=''.join(c for c in str(expected.get('phone') or '') if c.isdigit())
    expected_id=expected.get('telegram_id')
    mismatch=(actual_id is not None and expected_id not in (None,'',0) and str(actual_id)!=str(expected_id)) or (actual_phone and expected_phone and actual_phone!=expected_phone)
    if mismatch:
        result.update(alive=False,fatal=False,observed_freeze_status=result.get('freeze_status'),freeze_status='unknown',identity_mismatch=True,
                      error='Номер или Telegram ID сессии не совпадает с карточкой. Товар не изменён; проверьте привязку session-файла.')
    return result

def decode(value):
    if isinstance(value, types.JsonObject): return {v.key:decode(v.value) for v in value.value}
    if isinstance(value, types.JsonArray): return [decode(v) for v in value.value]
    if isinstance(value,(types.JsonString,types.JsonNumber,types.JsonBool)): return value.value
    if isinstance(value,types.JsonNull): return None
    return value

def freeze_error(result):
    try:
        since = _timestamp(result.get('freeze_since'))
    except (ValueError, OverflowError, OSError):
        since = 0
    date = _date(since) if since else 'Telegram не сообщил дату'
    text = 'Аккаунт заморожен Telegram.\nДата заморозки: ' + date
    try:
        deadline = _timestamp(result.get('freeze_until'))
    except (ValueError, OverflowError, OSError):
        deadline = 0
    if deadline > since:
        text += '\nСрок удаления без принятой апелляции: ' + _date(deadline)
    return text

async def check_freeze(manager,client):
    try:
        response=await manager._run_once(client(functions.help.GetAppConfigRequest(hash=0)))
        if isinstance(response,types.help.AppConfigNotModified): return {'freeze_status':'unknown'}
        config=decode(getattr(response,'config',None))
        if not isinstance(config,dict): return {'freeze_status':'unknown'}
        value=config.get('freeze_since_date',0)
        try:
            stamp = _timestamp(value)
        except (ValueError, OverflowError, OSError):
            return {'freeze_status':'unknown'}
        if not stamp:
            if config.get('freeze_until_date') not in (None, 0, '0') or config.get('freeze_appeal_url'):
                return {'freeze_status':'unknown'}
            return {'freeze_status':'active'}
        result={'freeze_status':'frozen','freeze_source':'app_config','freeze_since':int(stamp),'freeze_until':config.get('freeze_until_date'),
                'freeze_appeal_url':config.get('freeze_appeal_url')}
        result['error']=freeze_error(result)
        return result
    except Exception as exc:
        name=type(exc).__name__
        if is_frozen_rpc_error(exc):
            result={'freeze_status':'frozen','freeze_source':'rpc'}
            result['error']=freeze_error(result)
            return result
        logger.info('Freeze query inconclusive | error_type=%s',name)
        return {'freeze_status':'unknown'}

def finish_check(result, me=None):
    result=dict(result)
    if me is not None:
        result.update(user_id=me.id,phone=getattr(me,'phone','') or '',
                      username=getattr(me,'username','') or '',first_name=getattr(me,'first_name','') or '')
    status=result.get('freeze_status','unknown')
    if status=='frozen':
        if result.get('error_type') and 'freeze_source' not in result:
            result['freeze_source'] = 'rpc'
        result.update(alive=False,fatal=True,error=freeze_error(result))
    elif result.get('alive') and status!='active':
        result.update(alive=False,fatal=False,freeze_status='unknown',
                      error='Авторизация доступна, но Telegram не подтвердил статус заморозки.')
    logger.info('Account verification result | freeze=%s | since=%s | source=%s | alive=%s | fatal=%s',
                result.get('freeze_status','unknown'),result.get('freeze_since','—'),
                result.get('freeze_source','unknown'),result.get('alive'),result.get('fatal'))
    return result
