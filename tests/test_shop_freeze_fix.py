import ast
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from shopbot.freeze_check import check_freeze,finish_check


class ShopFreezeTests(unittest.IsolatedAsyncioTestCase):
    async def test_unknown_is_not_healthy_and_is_not_removed(self):
        result=finish_check({'alive':True,'fatal':False,'freeze_status':'unknown'},NS(id=42,phone='79990000000'))
        self.assertFalse(result['alive']); self.assertFalse(result['fatal'])
        self.assertEqual(result['user_id'],42)

    async def test_results_do_not_leak_between_accounts(self):
        async def run(awaitable): return await awaitable
        manager=NS(_run_once=run)
        client=AsyncMock(side_effect=[NS(config={'freeze_since_date':1760000000}),NS(config={}),NS(config={'freeze_since_date':'0'}),NS(config={'freeze_since_date':'broken'})])
        results=[await check_freeze(manager,client) for _ in range(4)]
        self.assertEqual([r['freeze_status'] for r in results],['frozen','active','active','unknown'])
        self.assertNotIn('freeze_since',results[1])

    async def test_frozen_result_contains_actual_identity(self):
        result=finish_check({'alive':False,'fatal':True,'freeze_status':'frozen','freeze_since':1760000000},NS(id=77,phone='79991111111'))
        self.assertEqual(result['phone'],'79991111111'); self.assertEqual(result['user_id'],77)
        self.assertIn('UTC+5',result['error'])

    async def test_installer_is_idempotent_and_preserves_other_methods(self):
        root=Path(__file__).resolve().parent.parent
        patched=runpy.run_path(str(root/'tools/install_shop_freeze_fix.py'))['patched']
        source=(root/'shopbot/session_flow.py').read_text(encoding='utf-8')
        once=patched(source); twice=patched(once)
        self.assertEqual(ast.dump(ast.parse(once)),ast.dump(ast.parse(twice)))
        def methods(text):
            cls=next(n for n in ast.parse(text).body if isinstance(n,ast.ClassDef) and n.name=='ShopSessionManager')
            return {n.name:ast.dump(n) for n in cls.body if isinstance(n,(ast.FunctionDef,ast.AsyncFunctionDef))}
        before,after=methods(source),methods(once)
        changed={'_verify_account_alive_once','_verify_session_file_alive_once','_check_account_freeze_status'}
        self.assertEqual({k:v for k,v in before.items() if k not in changed},{k:v for k,v in after.items() if k not in changed})
