import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from telethon import errors, types

from shopbot import app, db
from shopbot.freeze_check import check_freeze, finish_check, freeze_error
from shopbot.session_flow import ShopSessionManager
from shopbot.shop_scan import mark_dead_if_unchanged
from tools.freeze_timeline import summarize


class DiagnosticsTests(unittest.IsolatedAsyncioTestCase):
    def test_timeline_groups_repeats_without_printing_private_fields(self):
        line = ('2026-12-25T17:48:46.568+03:00 | Account verification result | session=secret '
                '| actual_id=12345678 | actual_phone=987654321 | freeze=frozen | since=1798206518')
        rows = list(summarize([
            line.replace('17:48', '18:48'), line, line.replace('12345678','22345678'),
            line.replace('1798206518','unknown'), 'not a record',
        ]))
        self.assertEqual(len(rows), 3)
        self.assertIn('без даты 1', rows[1])
        self.assertIn('25.12.2026 18:48:38', rows[2])
        self.assertIn('25.12.2026 19:48:46', rows[2])
        self.assertIn('Записей 3', rows[2])
        self.assertIn('записях 2', rows[2])
        for value in ('secret', '12345678', '987654321', '22345678'):
            self.assertNotIn(value, str(rows))

    async def check_response(self, response):
        async def run(call):
            return await call

        client = AsyncMock()
        if isinstance(response, Exception):
            client.side_effect = response
        else:
            client.return_value = response
        return await check_freeze(NS(_run_once=run), client)

    async def test_embedded_marker_is_not_a_freeze(self):
        for text in ('proxy mentioned FROZEN_METHOD_INVALID', 'FrozenParticipantMissingError.tmp',
                     'FROZEN_METHOD_INVALID_EXTRA', 'failed: FROZEN_PARTICIPANT_MISSING'):
            exc = OSError(text)
            self.assertFalse(ShopSessionManager._verification_exception_result(exc)['fatal'])
            self.assertEqual((await self.check_response(exc))['freeze_status'], 'unknown')
            self.assertNotIn('замороженный', app.dead_product_reason(text))

    async def test_real_telethon_exceptions_have_no_invented_date(self):
        for cls in (errors.FrozenMethodInvalidError, errors.FrozenParticipantMissingError):
            exc = cls(request=None)
            for result in (ShopSessionManager._verification_exception_result(exc),
                           await self.check_response(exc)):
                self.assertEqual(result['freeze_source'], 'rpc')
                self.assertIn('не сообщил дату', result['error'])
                self.assertNotIn('freeze_since', result)

    async def test_invalid_or_conflicting_fields(self):
        for value in (True, -1, 0.75, '1.5', '1e9', '1_000', 'NaN', float('inf'), 10**30):
            result = await self.check_response(NS(config={'freeze_since_date': value}))
            self.assertEqual(result['freeze_status'], 'unknown')
            self.assertIn('не сообщил дату', freeze_error({'freeze_since': value}))
        for response in (types.help.AppConfigNotModified(), NS(config={'freeze_until_date': 1798206518}),
                         NS(config={'freeze_since_date': 0, 'freeze_appeal_url': 'private'})):
            self.assertEqual((await self.check_response(response))['freeze_status'], 'unknown')

    async def test_distinguish_deadline_from_freeze_time(self):
        response = types.help.AppConfig(hash=1, config=types.JsonObject([
            types.JsonObjectValue('freeze_since_date', types.JsonNumber(1798206518.0)),
            types.JsonObjectValue('freeze_until_date', types.JsonNumber(1798292918.0)),
            types.JsonObjectValue('freeze_appeal_url', types.JsonString('private')),
        ]))
        observed = await self.check_response(response)
        with self.assertLogs('shopbot.freeze_check', level='INFO') as events:
            result = finish_check(dict(observed, alive=True, session_path='private'), NS(id=11, phone='private'))
        self.assertEqual(result['freeze_status'], 'frozen')
        self.assertTrue(result['fatal'])
        self.assertIn('25.12.2026 18:48:38 (UTC+5)', result['error'])
        self.assertIn('удаления без принятой апелляции: 26.12.2026', result['error'])
        self.assertNotIn('private', result['error'] + str(events.output))

    async def test_old_check_cannot_overwrite_new_database_state(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(db, 'DB_PATH', Path(temp)/'test.db'):
            async with db.get_db_conn() as conn:
                await conn.execute('CREATE TABLE products(product_id PRIMARY KEY, status, sold_to, session_path, telegram_id, phone)')
                await conn.execute("INSERT INTO products VALUES(1,'available',NULL,'a',123,'456')")
                await conn.commit()
                original = await db.get_product(1)
                for change in ("status='sold', sold_to=100", "status='removed'", "session_path='b'",
                               "telegram_id=124", "phone='789'", "sold_to=200"):
                    await conn.execute("UPDATE products SET status='available',sold_to=NULL,session_path='a',telegram_id=123,phone='456'")
                    await conn.execute('UPDATE products SET ' + change)
                    await conn.commit()
                    before = dict(await db.get_product(1))
                    self.assertFalse(await mark_dead_if_unchanged(db.get_db_conn, original))
                    self.assertEqual(dict(await db.get_product(1)), before)
                await conn.execute('UPDATE products SET sold_to=NULL')
                await conn.commit()
                self.assertTrue(await mark_dead_if_unchanged(db.get_db_conn, original))
                self.assertFalse(await mark_dead_if_unchanged(db.get_db_conn, original))
