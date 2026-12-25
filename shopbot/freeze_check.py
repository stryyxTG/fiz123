"""Shared, fail-closed freeze classification for shop and vault checks."""
import logging
import math
from datetime import datetime, timedelta, timezone
from telethon import functions, types

logger = logging.getLogger(__name__)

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
        stamp=float(result.get('freeze_since'))
        if isinstance(result.get('freeze_since'),bool) or not math.isfinite(stamp) or stamp<=0: raise ValueError()
        date=datetime.fromtimestamp(stamp,timezone(timedelta(hours=5))).strftime('%d.%m.%Y %H:%M:%S')+' (UTC+5)'
    except (TypeError,ValueError,OverflowError,OSError): date='Telegram не сообщил дату'
    return 'Аккаунт заморожен Telegram.\nДата заморозки: '+date

async def check_freeze(manager,client):
    try:
        response=await manager._run_once(client(functions.help.GetAppConfigRequest(hash=0)))
        if isinstance(response,types.help.AppConfigNotModified): return {'freeze_status':'unknown'}
        config=decode(getattr(response,'config',None))
        if not isinstance(config,dict): return {'freeze_status':'unknown'}
        value=config.get('freeze_since_date',0)
        if isinstance(value,bool): return {'freeze_status':'unknown'}
        try:
            stamp=float(value)
            if not math.isfinite(stamp) or stamp<0 or not stamp.is_integer(): raise ValueError()
            if stamp: datetime.fromtimestamp(stamp,timezone.utc)
        except (TypeError,ValueError,OverflowError,OSError): return {'freeze_status':'unknown'}
        if not stamp: return {'freeze_status':'active'}
        result={'freeze_status':'frozen','freeze_source':'app_config','freeze_since':int(stamp),'freeze_until':config.get('freeze_until_date'),
                'freeze_appeal_url':config.get('freeze_appeal_url')}
        result['error']=freeze_error(result)
        return result
    except Exception as exc:
        name=type(exc).__name__
        message=str(getattr(exc,'message','') or '').upper()
        if name in {'FrozenMethodInvalidError','FrozenParticipantMissingError'} or message in {'FROZEN_METHOD_INVALID','FROZEN_PARTICIPANT_MISSING'}:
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
    if result.get('alive') and status!='active':
        result.update(alive=False,fatal=False,freeze_status='unknown',
                      error='Авторизация доступна, но отсутствие заморозки не подтверждено. Нужна повторная проверка; товар не снимать.')
    if status=='frozen':
        result.update(alive=False,fatal=True,error=freeze_error(result))
    logger.info('Account verification result | session=%s | actual_id=%s | actual_phone=%s | freeze=%s | since=%s | alive=%s | fatal=%s',
                result.get('session_path','—'),result.get('user_id','—'),result.get('phone','—'),
                result.get('freeze_status','unknown'),result.get('freeze_since','—'),result.get('alive'),result.get('fatal'))
    return result
