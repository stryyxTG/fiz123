"""Real SQLite/JSON lifecycle and locking tests; Telegram clients remain offline."""
import asyncio
import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock, patch

from telethon.crypto import AuthKey
from telethon.sessions import SQLiteSession
from shopbot import session_metadata as meta, session_guard as guards
from shopbot import session_flow as flow, vault_app as app, vault_db as db


def make_session(path, key=None):
    key = key or bytes(range(256))
    base=path.parent/uuid.uuid4().hex
    session=SQLiteSession(str(base))
    session.set_dc(2,'149.154.167.51',443)
    session.auth_key=AuthKey(key)
    session.save(); session.close()
    Path(str(base)+'.session').replace(path)


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.settings=NS(api_id=2040,api_hash='test',admin_ids={1})
        self.manager=flow.ShopSessionManager(self.settings)
        self.patches=[patch.object(guards,'LOCK_DIR',self.root/'locks'),
                      patch.object(app,'RUNTIME_DIR',self.root),
                      patch.object(app,'FILES',self.root/'storage'),
                      patch.object(app,'manager',self.manager),
                      patch.object(app,'settings',self.settings),
                      patch.object(app,'scan_lock',asyncio.Lock()),
                      patch.object(db,'DB_PATH',self.root/'vault.db')]
        for p in self.patches: p.start()
        app.FILES.mkdir(); db.init()

    def tearDown(self):
        for p in reversed(self.patches): p.stop()
        self.temp.cleanup()

    def session(self,name='source.session',key=None):
        path=self.root/name; make_session(path,key); return path

    def fake_client(self):
        return NS(connect=AsyncMock(), is_connected=Mock(return_value=True),
                  is_user_authorized=AsyncMock(return_value=True),
                  get_me=AsyncMock(return_value=NS(id=42,phone='79990000000',username='tester',first_name='Test')),
                  disconnect=AsyncMock())

    async def test_finalizing_login_copies_committed_wal_and_metadata(self):
        source = self.session()
        source.with_suffix('.json').write_text('{"app_id":2040}', encoding='utf-8')
        base = self.root/'products'/'item'
        client = self.fake_client()
        self.manager.active[1] = NS(temp_session_base=source.with_suffix(''), client=client)
        with closing(sqlite3.connect(source)) as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.execute('CREATE TABLE wal_test (value)')
            conn.execute('INSERT INTO wal_test VALUES (42)')
            conn.commit()
            with patch.object(flow, 'product_session_base_path', return_value=base):
                path = await self.manager.finalize_product_session(1, 10)
            with closing(sqlite3.connect(path)) as dest:
                self.assertEqual(dest.execute('SELECT value FROM wal_test').fetchone(), (42,))
        self.assertEqual(path.with_suffix('.json').read_text(encoding='utf-8'), '{"app_id":2040}')
        self.assertNotIn(1, self.manager.active)

    async def test_failed_disconnect_does_not_publish_session(self):
        source = self.session()
        base = self.root/'item'
        client = self.fake_client()
        client.disconnect.side_effect = ConnectionError('disconnect failed')
        self.manager.active[1] = NS(temp_session_base=source.with_suffix(''), client=client)
        with patch.object(flow, 'product_session_base_path', return_value=base):
            with self.assertRaises(ConnectionError):
                await self.manager.finalize_product_session(1, 10)
        self.assertTrue(source.exists())
        self.assertFalse(base.with_suffix('.session').exists())

    async def test_normal_checks_use_profile_without_extra_authorization_probe(self):
        path = self.session()
        client = self.fake_client()
        client.is_user_authorized.return_value = False
        self.manager._build_client = Mock(return_value=client)
        self.manager._check_account_freeze_status = AsyncMock(return_value={'freeze_status': 'active'})
        self.manager._get_product_session_path = AsyncMock(return_value=str(path))
        self.assertTrue((await self.manager.verify_session_file_alive(path))['alive'])
        self.assertTrue((await self.manager.verify_account_alive(1))['alive'])
        client.is_user_authorized.assert_not_awaited()
        self.assertEqual(client.disconnect.await_count, 2)

    async def test_existing_profile_survives_real_import_and_second_connection(self):
        source=self.session('ACCOUNT.SESSION')
        raw={'app_id':2040,'app_hash':'test','device':'Original device','sdk':'Original OS',
             'app_version':'1.2.3','lang_code':'ru','system_lang_code':'ru-RU'}
        original_json=source.with_suffix('.JSON')
        original_json.write_text(json.dumps(raw),encoding='utf-8')
        before=(source.read_bytes(),original_json.read_bytes())
        profiles=[]
        def build(path,proxy,metadata):
            profiles.append(metadata.copy())
            self.assertTrue(str(path).endswith('.session'))
            return self.fake_client()
        self.manager._build_client=Mock(side_effect=build)
        self.manager._check_account_freeze_status=AsyncMock(return_value={'freeze_status':'active'})
        await app.import_session(source)
        stored=Path(db.listing()[0]['session_path'])
        await self.manager.verify_session_file_alive(stored)
        self.assertEqual(len(profiles),2)
        connection_keys=('api_id','api_hash','device_model','system_version','app_version','lang_code','system_lang_code','lang_pack')
        self.assertEqual({key:profiles[0][key] for key in connection_keys},
                         {key:profiles[1][key] for key in connection_keys})
        self.assertEqual(profiles[0]['device_model'],'Original device')
        self.assertEqual(profiles[0]['lang_code'],'ru')
        self.assertEqual(before,(source.read_bytes(),original_json.read_bytes()))
        self.assertEqual(guards.session_identity(source),guards.session_identity(stored))

    async def test_missing_json_uses_stable_profile_not_random(self):
        source=self.session()
        with patch.object(meta,'random_desktop_profile',side_effect=AssertionError('Random profile used')):
            first=app.metadata(source); second=app.metadata(source)
        self.assertEqual(first,second)

    async def test_incomplete_and_conflicting_api_pairs_fail_before_client(self):
        source=self.session()
        for raw in ({'app_id':4}, {'api_hash':'test'},
                    {'app_id':4,'app_hash':'a','api_id':2040,'api_hash':'b'},
                    {'api_id':'broken','api_hash':'test'}, []):
            source.with_suffix('.json').write_text(json.dumps(raw))
            with patch.object(self.manager,'verify_session_file_alive',AsyncMock()) as verify:
                with self.assertRaises(ValueError): await app.import_session(source)
                verify.assert_not_awaited()
        self.assertFalse(db.listing())

    async def test_invalid_sqlite_is_rejected_before_client(self):
        source=self.root/'bad.session'; source.write_bytes(b'not sqlite')
        with patch.object(self.manager,'verify_session_file_alive',AsyncMock()) as verify:
            with self.assertRaises(sqlite3.DatabaseError): await app.import_session(source)
            verify.assert_not_awaited()

    async def test_uppercase_session_and_json_work_with_real_compatibility_code(self):
        source=self.session('Mixed.SESSION')
        source.with_suffix('.JSON').write_text(json.dumps({'app_id':2040,'app_hash':'test'}))
        compatible=meta.ensure_telethon_compatible_session_file(source)
        self.assertTrue(str(compatible).endswith('.session'))
        self.assertTrue(compatible.exists())
        self.assertEqual(app.metadata(compatible)['api_hash'],'test')
        client=SQLiteSession(str(compatible))
        try: self.assertEqual(client.auth_key.key,bytes(range(256)))
        finally: client.close()

    async def test_api_pair_and_language_are_preserved(self):
        raw={'app_id':4,'app_hash':'other','lang_code':'de','system_lang_code':'de-DE'}
        normalized=meta.normalize_session_metadata(raw,default_api_id=2040,default_api_hash='test')
        self.assertEqual((normalized['api_id'],normalized['api_hash']),(4,'other'))
        self.assertEqual(normalized['system_lang_code'],'de-DE')

    async def test_client_disables_hidden_retries_and_unneeded_updates(self):
        source=self.session()
        with patch.object(flow,'build_telegram_client') as build:
            self.manager._build_client(source,None)
        kwargs=build.call_args.kwargs
        self.assertEqual(kwargs['request_retries'],0)
        self.assertEqual(kwargs['connection_retries'],0)
        self.assertEqual(kwargs['flood_sleep_threshold'],0)
        self.assertFalse(kwargs['receive_updates'])

    async def test_connect_does_not_multiply_retry_budget(self):
        client=self.fake_client(); client.connect.side_effect=ConnectionError('offline')
        with self.assertRaises(ConnectionError):
            await self.manager._connect_with_backoff(client,max_retries=6)
        self.assertEqual(client.connect.await_count,1)

    async def test_verification_has_two_attempts_and_fatal_errors_are_not_retried(self):
        source=self.session()
        for result,expected in (({'alive':False,'fatal':False,'error':'connection timeout'},2),
                                ({'alive':False,'fatal':True,'freeze_status':'frozen'},1),
                                ({'alive':False,'fatal':False,'error':'FloodWaitError'},1)):
            check=AsyncMock(return_value=result)
            with patch.object(self.manager,'_verify_session_file_alive_once',check), patch.object(flow.asyncio,'sleep',AsyncMock()):
                await self.manager.verify_session_file_alive(source)
            self.assertEqual(check.await_count,expected)

    async def test_copied_authorization_cannot_be_used_concurrently(self):
        first=self.session(); second=self.root/'copy.session'
        meta.snapshot_session_database(first,second)
        self.assertEqual(guards.session_identity(first),guards.session_identity(second))
        entered=asyncio.Event()
        async def wait():
            async with guards.session_guard(second): entered.set()
        async with guards.session_guard(first):
            task=asyncio.create_task(wait())
            await asyncio.sleep(.1)
            self.assertFalse(entered.is_set())
        await asyncio.wait_for(task,2)
        self.assertTrue(entered.is_set())

    async def test_file_lock_blocks_another_process_and_releases_afterwards(self):
        source=self.session()
        repo=str(Path(__file__).resolve().parent.parent)
        script='''import sys,asyncio
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from shopbot import session_guard as g
g.LOCK_DIR=Path(sys.argv[2])
async def main():
    try:
        async with g.session_guard(Path(sys.argv[3]),timeout=.2): return 1
    except TimeoutError: return 0
sys.exit(asyncio.run(main()))
'''
        async with guards.session_guard(source):
            result=await asyncio.to_thread(subprocess.run,[sys.executable,'-c',script,repo,str(guards.LOCK_DIR),str(source)],capture_output=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stderr.decode(errors='replace'))
        async with guards.session_guard(source,timeout=.2): pass

    async def test_cancelled_lock_holder_releases_authorization(self):
        source=self.session(); entered=asyncio.Event()
        async def hold():
            async with guards.session_guard(source):
                entered.set(); await asyncio.Future()
        task=asyncio.create_task(hold()); await entered.wait(); task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        async with guards.session_guard(source,timeout=.2): pass

    async def test_scan_rejects_duplicate_launch_and_can_run_again(self):
        entered=asyncio.Event(); release=asyncio.Event()
        async def run(q): entered.set(); await release.wait()
        def query():
            return NS(data='scan',from_user=NS(id=1),answer=AsyncMock(),
                      message=NS(edit_text=AsyncMock(),answer=AsyncMock()))
        first,second=query(),query()
        with patch.object(app,'run_scan',side_effect=run) as scan:
            task=asyncio.create_task(app.callback(first,NS()))
            await entered.wait()
            await app.callback(second,NS())
            self.assertIn('уже выполняется',second.message.edit_text.call_args.args[0])
            self.assertEqual(scan.await_count,1)
            release.set(); await task
            await app.callback(query(),NS())
            self.assertEqual(scan.await_count,2)

    async def test_snapshot_contains_wal_and_leaves_source_unchanged(self):
        source=self.session(); dest=self.root/'snapshot.session'
        with closing(sqlite3.connect(source)) as connection:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.execute('CREATE TABLE test_wal(value TEXT)')
            connection.execute("INSERT INTO test_wal VALUES ('committed')"); connection.commit()
            meta.snapshot_session_database(source,dest)
            with closing(sqlite3.connect(dest)) as copied:
                self.assertEqual(copied.execute('SELECT value FROM test_wal').fetchone()[0],'committed')
                self.assertEqual(copied.execute('SELECT auth_key FROM sessions').fetchone()[0],bytes(range(256)))

    async def test_unknown_freeze_import_is_not_added(self):
        source=self.session()
        with patch.object(self.manager,'verify_session_file_alive',AsyncMock(return_value={'alive':True,'freeze_status':'unknown'})):
            result=await app.import_session(source)
        self.assertIn('не подтверждён',result); self.assertFalse(db.listing())

    async def test_empty_authorization_never_opens_telegram_client(self):
        source=self.session()
        with closing(sqlite3.connect(source)) as connection:
            connection.execute('UPDATE sessions SET auth_key=NULL'); connection.commit()
        with patch.object(self.manager,'_build_client') as build:
            result=await self.manager.verify_session_file_alive(source)
        self.assertFalse(result['alive']); build.assert_not_called()

    async def test_global_connection_limit_covers_simultaneous_verifications(self):
        sources=[self.session(f'{i}.session',bytes([i+1])*256) for i in range(8)]
        started=asyncio.Event(); release=asyncio.Event(); active=0; peak=0
        async def check(*args,**kwargs):
            nonlocal active,peak
            active+=1; peak=max(peak,active)
            if active==5: started.set()
            try: await release.wait()
            finally: active-=1
            return {'alive':True,'freeze_status':'active'}
        tasks=[]
        with patch.object(self.manager,'_verify_session_file_alive_once',side_effect=check):
            try:
                tasks=[asyncio.create_task(self.manager.verify_session_file_alive(source)) for source in sources]
                await asyncio.wait_for(started.wait(),10)
                self.assertEqual(peak,5)
            finally:
                release.set()
                await asyncio.gather(*tasks)
        self.assertLessEqual(peak,5)

    async def test_invalid_proxy_is_not_silently_replaced_with_direct_connection(self):
        from shopbot import proxy_utils
        source=self.session()
        with patch.object(proxy_utils,'TelegramClient') as client:
            with self.assertRaises((RuntimeError,ValueError)):
                self.manager._build_client(source,{'type':'socks5','host':'example.invalid','port':0})
        client.assert_not_called()

    async def test_ambiguous_json_names_are_rejected(self):
        source=self.session()
        # Simulate the directory listing on a case-sensitive filesystem.
        with patch.object(Path,'iterdir',return_value=iter([self.root/'source.json',self.root/'SOURCE.JSON'])):
            with self.assertRaisesRegex(ValueError,'Неоднозначные'):
                meta.session_json_path(source)

    async def test_tdata_converter_cannot_open_hidden_connection(self):
        source=self.session()
        source.with_suffix('.json').write_text(json.dumps({'api_id':2040,'api_hash':'test','user_id':42}))
        client=NS(disconnect=AsyncMock(),session=NS(close=lambda:None))
        async def convert(**kwargs):
            await client.connect()  # Future converter versions must still stay offline.
        client.ToTDesktop=convert
        modules={'opentele2.api':NS(API=NS(TelegramDesktop=object()),UseCurrentSession=object()),
                 'opentele2.tl':NS(TelegramClient=lambda *args,**kwargs:client)}
        folder=self.root/'tdata'; folder.mkdir()
        with patch.dict('sys.modules',modules):
            with self.assertRaisesRegex(RuntimeError,'запрещено'):
                await app.tdata_archive({'session_path':str(source)},folder)
        client.disconnect.assert_awaited_once()

    @unittest.skipUnless(importlib.util.find_spec('opentele2'), 'opentele2 is not installed in this Python')
    async def test_installed_tdata_converter_exports_without_network(self):
        source=self.session()
        source.with_suffix('.json').write_text(json.dumps({'api_id':2040,'api_hash':'test','user_id':42}))
        before=source.read_bytes()
        folder=self.root/'actual_tdata'; folder.mkdir()
        archive=await app.locked_tdata_archive({'session_path':str(source)},folder)
        import zipfile
        with zipfile.ZipFile(archive) as z:
            self.assertTrue(z.namelist())
            self.assertTrue(all(name.startswith('tdata/') for name in z.namelist()))
        self.assertEqual(source.read_bytes(),before)
