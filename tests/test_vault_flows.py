"""Offline handler tests: temporary databases/files, no Telegram connections."""
import asyncio
import json
import tempfile
import unittest
import zipfile
import uuid
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

from shopbot import vault_app as app, vault_db as db
from shopbot import session_guard as guards


class State:
    def __init__(self, value=None, **data):
        self.value, self.data = value, data
    async def get_state(self): return self.value
    async def get_data(self): return self.data.copy()
    async def set_state(self, value): self.value = value.state
    async def update_data(self, **data): self.data.update(data)
    async def clear(self): self.value, self.data = None, {}


class VaultFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.patches = [
            patch.object(db, 'DB_PATH', self.root/'vault.db'),
            patch.object(app, 'FILES', self.root/'sessions'),
            patch.object(app, 'RUNTIME_DIR', self.root),
            patch.object(guards, 'LOCK_DIR', self.root/'locks'),
            patch.object(app, 'scan_lock', asyncio.Lock()),
            patch.object(app, 'settings', NS(admin_ids={1},api_id=2040,api_hash='test')),
            patch.object(app, 'manager', NS(cleanup=AsyncMock(),
                verify_session_file_alive=AsyncMock(return_value={'alive':True,'phone':'79990000000'}),
                fetch_code_from_session_path=AsyncMock(return_value='12345'),
                logout_and_delete_session_path=AsyncMock(return_value=True))),
        ]
        for p in self.patches: p.start()
        app.FILES.mkdir(); db.init(); app.cooldowns.clear(); app.locks.clear()

    def tearDown(self):
        for p in reversed(self.patches): p.stop()
        self.temp.cleanup()

    def msg(self, uid=1, text=None):
        return NS(from_user=NS(id=uid,username='tester'),text=text,
                  chat=NS(id=uid,type='private'), message_id=10,document=None,
                  answer=AsyncMock(),edit_text=AsyncMock(),answer_document=AsyncMock(),
                  bot=NS(download=AsyncMock(),copy_message=AsyncMock()))

    def query(self, action, uid=1):
        return NS(from_user=NS(id=uid),data=action,message=self.msg(uid),answer=AsyncMock())

    def account(self, owner=2):
        source=self.root/'source.session'; self.make_session(source)
        source.with_suffix('.json').write_text(json.dumps({'api_id':2040,'api_hash':'test','user_id':42}))
        db.add('79990000000', source)
        return db.allocate(owner) if owner else db.get(db.listing()[0]['id'])

    def make_session(self,path):
        from telethon.sessions import SQLiteSession
        from telethon.crypto import AuthKey
        base=path.parent/uuid.uuid4().hex
        session=SQLiteSession(str(base))
        session.set_dc(2,'149.154.167.51',443)
        session.auth_key=AuthKey(bytes(range(256)))
        session.save(); session.close()
        Path(str(base)+'.session').replace(path)

    async def test_middleware_permanent_password_and_existing_access(self):
        handler=AsyncMock(); password=db.current_password(); m=self.msg(2,password)
        await app.Access()(handler,NS(message=m,callback_query=None),{})
        self.assertTrue(db.has_access(2)); self.assertEqual(password,db.current_password())
        handler.assert_not_awaited()
        await app.Access()(handler,NS(message=self.msg(2,'/start'),callback_query=None),{})
        handler.assert_awaited_once()

    async def test_middleware_rejects_password_and_callback_without_access(self):
        handler=AsyncMock()
        await app.Access()(handler,NS(message=self.msg(2,'wrong'),callback_query=None),{})
        q=self.query('take',2)
        await app.Access()(handler,NS(message=None,callback_query=q),{})
        handler.assert_not_awaited(); q.answer.assert_awaited_once()

    async def test_revoked_user_cannot_use_old_buttons(self):
        db.grant(2,'tester',db.current_password()); db.revoke(2)
        handler=AsyncMock(); q=self.query('take',2)
        await app.Access()(handler,NS(message=None,callback_query=q),{})
        handler.assert_not_awaited()

    async def test_group_messages_are_ignored_even_for_admin(self):
        handler=AsyncMock(); m=self.msg(); m.chat.type='group'
        await app.Access()(handler,NS(message=m,callback_query=None),{})
        handler.assert_not_awaited()

    async def test_every_admin_button_is_denied_to_user(self):
        for row in app.admin_kb().inline_keyboard:
            for button in row:
                if button.callback_data=='home': continue
                q=self.query(button.callback_data,2)
                await app.callback(q,State())
                q.message.edit_text.assert_not_awaited(); q.message.answer_document.assert_not_awaited()

    async def test_foreign_account_actions_are_denied(self):
        a=self.account()
        for verb in ('open','code','session','tdata','end','end_ask'):
            q=self.query(f'{verb}:{a["id"]}',3)
            await app.callback(q,State())
            q.message.edit_text.assert_not_awaited(); q.message.answer_document.assert_not_awaited()
        app.manager.fetch_code_from_session_path.assert_not_awaited()
        app.manager.logout_and_delete_session_path.assert_not_awaited()

    async def test_take_allocates_and_empty_stock_does_not_allocate(self):
        self.account(owner=None)
        q=self.query('take',2); await app.callback(q,State())
        self.assertEqual(len(db.listing('mine',2)),1)
        q=self.query('take',3); await app.callback(q,State())
        self.assertIn('Свободных',q.message.edit_text.call_args.args[0])
        self.assertFalse(db.listing('mine',3))

    async def test_code_success_logged_and_cooldown_enforced(self):
        a=self.account(); q=self.query(f'code:{a["id"]}',2)
        await app.callback(q,State()); await app.callback(q,State())
        app.manager.fetch_code_from_session_path.assert_awaited_once()
        self.assertTrue(db.get(a['id'])['code_at'])
        events=[e for e in db.pending_audit() if e['action']=='code']
        self.assertEqual([e['status'] for e in events],['success','cooldown'])
        self.assertNotIn('12345',json.dumps(events))

    async def test_failed_code_delivery_is_not_logged(self):
        a=self.account(); q=self.query(f'code:{a["id"]}',2)
        q.message.answer.side_effect=[RuntimeError('delivery failed'),None]
        with self.assertLogs(level='ERROR'): await app.callback(q,State())
        self.assertIsNone(db.get(a['id'])['code_at'])

    async def test_session_export_contains_pair_and_logs_only_after_delivery(self):
        a=self.account(); q=self.query(f'session:{a["id"]}',2)
        async def capture(file):
            with zipfile.ZipFile(file.path) as z:
                self.assertEqual(set(z.namelist()),{'79990000000.session','79990000000.json'})
                self.assertTrue(z.read('79990000000.session').startswith(b'SQLite format 3'))
                self.assertEqual(json.loads(z.read('79990000000.json'))['api_id'],2040)
        q.message.answer_document.side_effect=capture
        await app.callback(q,State()); self.assertTrue(db.get(a['id'])['session_at'])

    async def test_failed_file_delivery_is_not_logged(self):
        a=self.account(); q=self.query(f'session:{a["id"]}',2)
        q.message.answer_document.side_effect=RuntimeError('delivery failed')
        with self.assertLogs(level='ERROR'): await app.callback(q,State())
        self.assertIsNone(db.get(a['id'])['session_at'])
        events=[e for e in db.pending_audit() if e['action']=='session']
        self.assertEqual([e['status'] for e in events],['error'])

    async def test_termination_confirmation_and_success(self):
        a=self.account(); q=self.query(f'end_ask:{a["id"]}',2)
        await app.callback(q,State()); app.manager.logout_and_delete_session_path.assert_not_awaited()
        q=self.query(f'end:{a["id"]}',2); await app.callback(q,State())
        self.assertTrue(db.get(a['id'])['terminated_at'])
        await app.callback(self.query(f'code:{a["id"]}',2),State())
        app.manager.fetch_code_from_session_path.assert_not_awaited()

    async def test_failed_termination_does_not_mark_account(self):
        a=self.account(); app.manager.logout_and_delete_session_path.return_value=False
        with self.assertLogs(level='ERROR'):
            await app.callback(self.query(f'end:{a["id"]}',2),State())
        self.assertIsNone(db.get(a['id'])['terminated_at'])

    async def test_import_duplicate_leaves_no_orphan_files(self):
        source=self.root/'upload.session'; self.make_session(source)
        await app.import_session(source); await app.import_session(source)
        self.assertEqual(len(db.listing()),1)
        self.assertEqual(len(list(app.FILES.iterdir())),2)

    async def test_invalid_import_is_rejected_without_copy(self):
        source=self.root/'upload.session'; self.make_session(source)
        app.manager.verify_session_file_alive.return_value={'alive':False,'fatal':False,'error':'network'}
        result=await app.import_session(source)
        self.assertIn('не принят',result); self.assertFalse(db.listing())
        self.assertFalse(list(app.FILES.iterdir())); self.assertTrue(source.exists())

    async def test_scan_keeps_invalid_and_transient_accounts(self):
        self.account(owner=None)
        app.manager.verify_session_file_alive.return_value={'alive':False,'fatal':False}
        q=self.query('scan'); await app.callback(q,State())
        self.assertIn('повторная проверка: 1',q.message.edit_text.call_args.args[0])
        self.assertEqual(len(db.listing()),1)

    async def test_upload_rejects_zip_path_traversal(self):
        folder=self.root/'upload'; folder.mkdir(); m=self.msg()
        m.document=NS(file_name='bad.zip',file_size=200)
        async def download(document,destination):
            with zipfile.ZipFile(destination,'w') as z: z.writestr('../escape.session',b'bad')
        m.bot.download.side_effect=download
        with self.assertLogs(level='ERROR'):
            await app.message(m,State(app.Flow.files.state,folder=str(folder)))
        self.assertFalse((folder/'escape.session').exists())
        self.assertFalse((self.root/'escape.session').exists())

    async def test_home_cleans_abandoned_upload_folder(self):
        folder=self.root/'vault_upload_test'; folder.mkdir(); (folder/'a.session').write_bytes(b'test')
        await app.callback(self.query('home'),State(app.Flow.files.state,folder=str(folder)))
        self.assertFalse(folder.exists())

    async def test_finishing_uppercase_session_imports_it(self):
        folder=self.root/'upload'; folder.mkdir(); self.make_session(folder/'a.SESSION')
        await app.callback(self.query('files_done'),State(app.Flow.files.state,folder=str(folder)))
        self.assertEqual(len(db.listing()),1)

    async def test_proxy_save_and_delete(self):
        for text in ('socks5://localhost:1080','удалить'):
            with patch.object(app,'save_global_proxy') as save:
                await app.message(self.msg(text=text),State(app.Flow.proxy.state))
                save.assert_called_once()
                if text=='удалить': self.assertIsNone(save.call_args.args[0])

    async def test_phone_login_requests_twofa(self):
        app.manager.submit_code=AsyncMock(return_value={'ok':True,'need_password':True})
        state=State(app.Flow.code.state)
        await app.message(self.msg(text='12345'),state)
        self.assertEqual(state.value,app.Flow.twofa.state)

    async def test_broadcast_continues_after_blocked_recipient(self):
        for uid in (2,3): db.grant(uid,'tester',db.current_password())
        m=self.msg(text='news'); m.bot.copy_message.side_effect=[RuntimeError('blocked'),None]
        await app.message(m,State(app.Flow.broadcast.state))
        self.assertEqual(m.bot.copy_message.await_count,2)
        self.assertIn('Доставлено: 1. Ошибок: 1.',m.answer.call_args.args[0])

    async def test_tdata_uses_snapshot_and_contains_desktop_files(self):
        a=self.account()
        source=Path(a['session_path'])
        client=NS(ToTDesktop=AsyncMock(),disconnect=AsyncMock(),session=NS(close=lambda:None))
        def save(folder):
            path=Path(folder); path.mkdir(); (path/'key_data').write_bytes(b'desktop')
        client.ToTDesktop.return_value=NS(SaveTData=save)
        def factory(path,**kwargs):
            self.assertNotEqual(Path(path),source)
            self.assertTrue(Path(path).exists())
            self.assertEqual(kwargs['api_id'],2040)
            self.assertEqual(kwargs['api_hash'],'test')
            self.assertFalse(kwargs['auto_post_login'])
            return client
        modules={'opentele2.api':NS(API=NS(TelegramDesktop=object()),UseCurrentSession=object()),
                 'opentele2.tl':NS(TelegramClient=factory)}
        with patch.dict('sys.modules',modules):
            folder=self.root/'conversion'; folder.mkdir()
            result=await app.tdata_archive(a,folder)
        with zipfile.ZipFile(result) as z:
            self.assertEqual(z.namelist(),['tdata/key_data'])
            self.assertEqual(z.read('tdata/key_data'),b'desktop')
        client.disconnect.assert_awaited_once()
        self.assertEqual(client.UserId,42)

    async def test_tdata_success_logged_after_delivery(self):
        a=self.account(); q=self.query(f'tdata:{a["id"]}',2)
        with patch.object(app,'tdata_archive',AsyncMock(return_value=self.root/'mock.zip')):
            await app.callback(q,State())
        self.assertTrue(db.get(a['id'])['tdata_at'])

    async def test_corrupt_zip_cleans_partial_extraction(self):
        folder=self.root/'upload'; folder.mkdir(); m=self.msg()
        m.document=NS(file_name='corrupt.zip',file_size=200)
        async def download(document,destination):
            with zipfile.ZipFile(destination,'w') as z:
                z.writestr('a.session',b'first'); z.writestr('b.session',b'second')
        m.bot.download.side_effect=download
        original=zipfile.ZipFile.read
        def read(z, item, *args, **kwargs):
            if item.filename=='b.session': raise zipfile.BadZipFile('CRC failure')
            return original(z,item,*args,**kwargs)
        with patch.object(zipfile.ZipFile,'read',read), self.assertLogs(level='ERROR'):
            await app.message(m,State(app.Flow.files.state,folder=str(folder)))
        self.assertFalse(list(folder.iterdir()))

    async def test_admin_search_finds_free_and_issued_numbers(self):
        self.account(); db.add('79991111111','fake.session')
        m=self.msg(text='7999')
        await app.message(m,State(app.Flow.search.state))
        buttons=m.answer.call_args.kwargs['reply_markup'].inline_keyboard
        self.assertEqual(len(buttons),2)

    async def test_repeat_screen_does_not_send_error(self):
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.methods import EditMessageText
        q=self.query('home')
        q.message.edit_text.side_effect=TelegramBadRequest(EditMessageText(text='test'), 'Bad Request: message is not modified')
        await app.callback(q,State())
        q.message.answer.assert_not_awaited()

    async def test_owner_adds_admin_and_regular_admin_cannot_manage_admins(self):
        db.init_admins({1},1)
        state=State()
        await app.callback(self.query('admin_add'),state)
        self.assertEqual(state.value,app.Flow.admin_id.state)
        await app.message(self.msg(text='22'),state)
        self.assertTrue(app.admin(22))
        for action in ('admins:0','admin_add','admin_remove:1'):
            q=self.query(action,22)
            await app.callback(q,State())
            q.message.edit_text.assert_not_awaited()
        await app.message(self.msg(uid=22,text='33'),State(app.Flow.admin_id.state))
        self.assertFalse(app.admin(33))

    async def test_removed_config_admin_does_not_return_after_restart(self):
        db.init_admins({1,22},1)
        self.assertTrue(app.admin(22))
        await app.callback(self.query('admin_remove:22'),State())
        self.assertFalse(app.admin(22))
        db.init_admins({1,22},1)
        self.assertFalse(app.admin(22))

    async def test_owner_cannot_be_removed(self):
        db.init_admins({1},1)
        await app.callback(self.query('admin_remove:1'),State())
        self.assertTrue(app.admin(1))

    async def test_session_discovery_is_case_insensitive_on_linux(self):
        folder=self.root/'upload'; folder.mkdir()
        self.make_session(folder/'a.SESSION')
        # Emulate Linux glob semantics even on Windows.
        original=Path.rglob
        def linux_glob(path, pattern):
            if pattern=='*.session': return iter(())
            return original(path,pattern)
        with patch.object(Path,'rglob',linux_glob):
            await app.callback(self.query('files_done'),State(app.Flow.files.state,folder=str(folder)))
        self.assertEqual(len(db.listing()),1)

    async def test_input_audit_does_not_record_passwords_or_codes(self):
        m=self.msg(text='SECRET_PASSWORD_AND_CODE')
        handler=AsyncMock()
        await app.AuditActions()(handler,NS(message=m,callback_query=None),{'state':State(app.Flow.twofa.state)})
        events=db.pending_audit()
        self.assertNotIn(m.text,json.dumps(events))
        self.assertEqual(json.loads(events[0]['details'])['stage'],app.Flow.twofa.state)

    async def test_channel_outage_is_not_on_user_action_path(self):
        a=self.account(); q=self.query(f'code:{a["id"]}',2)
        await app.callback(q,State())
        self.assertTrue(db.get(a['id'])['code_at'])
        self.assertTrue(any(e['action']=='code' and e['status']=='success' for e in db.pending_audit()))

    async def test_scan_reports_freeze_date_in_message_and_audit(self):
        from datetime import datetime, timezone
        self.account(owner=None)
        stamp=int(datetime(2026,12,25,0,0,tzinfo=timezone.utc).timestamp())
        app.manager.verify_session_file_alive.return_value={'alive':False,'fatal':True,'freeze_status':'frozen','freeze_since':stamp}
        q=self.query('scan'); await app.callback(q,State())
        self.assertIn('Заморожены: 1',q.message.edit_text.call_args.args[0])
        self.assertIn('25.12.2026 05:00:00 (UTC+5)',q.message.answer.call_args.args[0])
        event=next(e for e in db.pending_audit() if e['action']=='scan')
        self.assertEqual(json.loads(event['details'])['freeze_since'],stamp)

    async def test_unknown_freeze_status_is_not_counted_as_confirmed_alive(self):
        self.account(owner=None)
        app.manager.verify_session_file_alive.return_value={'alive':True,'freeze_status':'unknown'}
        q=self.query('scan'); await app.callback(q,State())
        text=q.message.edit_text.call_args.args[0]
        self.assertIn('Живые: 0',text)
        self.assertIn('Мороз не проверен: 1',text)

    async def test_inconclusive_result_after_normalization_is_still_unknown(self):
        from shopbot.freeze_check import finish_check
        self.account(owner=None)
        app.manager.verify_session_file_alive.return_value = finish_check(
            {'alive': True, 'fatal': False, 'freeze_status': 'unknown'}
        )
        q = self.query('scan')
        await app.callback(q, State())
        text = q.message.edit_text.call_args.args[0]
        self.assertIn('Мороз не проверен: 1', text)
        self.assertIn('повторная проверка: 0', text)

    async def test_frozen_import_shows_date_without_saving_session(self):
        path=self.root/'upload.session'; self.make_session(path)
        app.manager.verify_session_file_alive.return_value={'alive':False,'freeze_status':'frozen'}
        result=await app.import_session(path,self.msg().from_user)
        self.assertIn('Telegram не сообщил дату',result)
        self.assertFalse(db.listing())
