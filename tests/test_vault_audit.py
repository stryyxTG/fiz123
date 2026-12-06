import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from shopbot import vault_db as db, vault_audit as audit


class AuditTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original = db.DB_PATH
        db.DB_PATH = Path(self.temp.name)/'vault.db'
        db.init()

    def tearDown(self):
        db.DB_PATH = self.original
        self.temp.cleanup()

    async def test_allocation_and_audit_are_atomic(self):
        db.add('79990000000','source.session')
        with patch.object(db, '_audit_insert',side_effect=RuntimeError('disk failure')):
            with self.assertRaises(RuntimeError): db.allocate(42,'tester')
        self.assertEqual(len(db.listing()),1)
        account = db.allocate(42,'tester')
        event = db.pending_audit()[0]
        self.assertEqual((event['actor_id'],event['username'],event['account_id'],event['phone']),
                         (42,'tester',account['id'],'79990000000'))
        self.assertEqual(event['action'],'number_allocated')

    async def test_successful_delivery_is_not_repeated(self):
        audit.record(NS(id=42,username='tester'),'session',account={'id':1,'phone':'79990000000'})
        bot=NS(send_message=AsyncMock())
        await audit.deliver_pending(bot,-100123)
        await audit.deliver_pending(bot,-100123)
        bot.send_message.assert_awaited_once()
        self.assertFalse(db.pending_audit())
        self.assertEqual(bot.send_message.call_args.args[0],-100123)
        text = bot.send_message.call_args.args[1]
        for value in ('tester','42','79990000000','session + JSON','Успешно'):
            self.assertIn(value,text)

    async def test_channel_failure_keeps_events_for_retry(self):
        audit.record(NS(id=42,username='tester'),'code')
        bot=NS(send_message=AsyncMock(side_effect=RuntimeError('unavailable')))
        with self.assertLogs(level='WARNING'): delay=await audit.deliver_pending(bot,-100123)
        self.assertEqual(delay,30); self.assertEqual(len(db.pending_audit()),1)
        db.init()  # still queued after database reinitialization
        bot.send_message.side_effect=None
        await audit.deliver_pending(bot,-100123)
        self.assertFalse(db.pending_audit())

    async def test_flood_wait_keeps_event_and_returns_telegram_delay(self):
        from aiogram.exceptions import TelegramRetryAfter
        from aiogram.methods import SendMessage
        audit.record(NS(id=42,username='tester'),'code')
        bot=NS(send_message=AsyncMock(side_effect=TelegramRetryAfter(
            SendMessage(chat_id=-100123,text='test'),'retry',retry_after=45)))
        self.assertEqual(await audit.deliver_pending(bot,-100123),45)
        self.assertEqual(len(db.pending_audit()),1)

    async def test_html_username_is_escaped(self):
        audit.record(NS(id=42,username='<test&>'),'open')
        text=audit.format_event(db.pending_audit()[0])
        self.assertIn('&lt;test&amp;&gt;',text)
        self.assertNotIn('<test&>',text)
