import ast
import runpy
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
from shopbot.freeze_check import check_freeze,finish_check


class ShopFreezeTests(unittest.IsolatedAsyncioTestCase):
    async def test_alternate_shop_status_helper_is_replaced_by_guarded_handler(self):
        root = Path(__file__).resolve().parent.parent
        patch_app = runpy.run_path(str(root/'tools/install_shop_freeze_fix.py'))['patched_app']
        current = (root/'shopbot/app.py').read_text(encoding='utf-8')
        old = current.replace(
            'changed = await mark_dead_if_unchanged(get_db_conn, product)',
            "changed = await legacy_update(product_id, status='dead')",
            1,
        )
        updated = patch_app(old, current)
        self.assertEqual(updated, patch_app(updated, current))
        node = next(n for n in ast.parse(updated).body if isinstance(n, ast.AsyncFunctionDef)
                    and n.name == 'mark_product_dead_after_failed_check')
        self.assertNotIn('legacy_update', ast.unparse(node))
        namespace = {'__package__': 'shopbot', 'get_db_conn': object(),
                     'notify_dead_product_to_admins': AsyncMock(),
                     'logger': NS(info=lambda *args: None, warning=lambda *args: None),
                     'mask_phone': lambda _: 'masked'}
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'legacy', 'exec'), namespace)
        product = {'product_id': 17, 'status': 'available', 'phone': 'test'}
        with patch('shopbot.shop_scan.mark_dead_if_unchanged', new_callable=AsyncMock) as change:
            change.return_value = False
            self.assertFalse(await namespace[node.name](product, 'reason', 'scan'))
            change.assert_awaited_once_with(namespace['get_db_conn'], product)
        namespace['notify_dead_product_to_admins'].assert_not_awaited()

    def test_legacy_summary_counts_and_conditional_update(self):
        root=Path(__file__).resolve().parent.parent
        script=runpy.run_path(str(root/'tools/install_shop_freeze_fix.py'))
        old = """
from .db import get_db_conn
async def admin_scan_start(query, state):
    pass
async def mark_product_dead_after_failed_check(product, error, context):
    changed = await update_product_status(product_id, 'dead')
    return changed
async def validate_resell_storage_accounts(results):
    invalid = sum(1 for item in results if item.get('status') in {'invalid', 'frozen'})
    return invalid
def dead_product_reason(error):
    text = error.casefold()
    if 'frozen' in text or 'заморож' in text:
        return 'frozen'
"""
        result = script['patched_app'](old)
        self.assertEqual(script['patched_app'](result), result)
        self.assertIn('await mark_dead_if_unchanged(get_db_conn, product)', result)
        self.assertNotIn('await update_product_status', result)
        self.assertIn("item.get('status') == 'invalid'", result)
        self.assertIn('text.startswith', result)

    async def test_deep_scan_delegates_to_enabled_scanner_and_preserves_files(self):
        root=Path(__file__).resolve().parent.parent
        script=runpy.run_path(str(root/'tools/install_shop_freeze_fix.py'))
        source=(root/'shopbot/app.py').read_text(encoding='utf-8')
        patched=script['patched_app'](source)
        self.assertEqual(ast.dump(ast.parse(patched)),ast.dump(ast.parse(script['patched_app'](patched))))
        nodes={n.name:n for n in ast.parse(patched).body if isinstance(n,ast.AsyncFunctionDef)}
        scan=nodes['admin_scan_start']; scan.decorator_list=[]
        module=ast.Module(body=[scan],type_ignores=[])
        namespace={'__name__':'shopbot.app','__package__':'shopbot','ensure_known_user':AsyncMock(),'is_admin':lambda uid:True,'safe_callback_answer':AsyncMock(),'safe_edit':AsyncMock(),
                   'CallbackQuery':object,'FSMContext':object}
        exec(compile(ast.fix_missing_locations(module),'test','exec'),namespace)
        with patch('shopbot.shop_scan.run_deep_scan',new_callable=AsyncMock) as run:
            await namespace['admin_scan_start'](NS(from_user=NS(id=1),message=object()),object())
            run.assert_awaited_once()
        cleanup=nodes['mark_product_dead_after_failed_check']
        self.assertFalse(any(isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='remove_product_files_without_logout' for n in ast.walk(cleanup)))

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
