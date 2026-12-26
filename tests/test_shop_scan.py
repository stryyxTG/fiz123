import asyncio
import unittest
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock,patch
from shopbot.shop_scan import run_deep_scan


class ShopScanTests(unittest.IsolatedAsyncioTestCase):
    async def test_runs_three_checks_concurrently_and_keeps_result_order(self):
        ns, state, query = self.setup_scan([None] * 7)
        active = 0
        peak = 0
        completed = []
        trio_started = asyncio.Event()

        async def verify(pid):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            if active == 3:
                trio_started.set()
            await trio_started.wait()
            await asyncio.sleep(0.005 if pid == 1 else 0)
            active -= 1
            completed.append(pid)
            return {'freeze_status': 'frozen', 'fatal': True, 'user_id': 99 + pid}

        ns['session_manager'].verify_account_alive.side_effect = verify
        await asyncio.wait_for(run_deep_scan(ns, query, state), timeout=3)
        self.assertEqual(peak, 3)
        self.assertNotEqual(completed[0], 1)
        marked = ns['mark_product_dead_after_failed_check'].await_args_list
        self.assertEqual([call.args[0]['product_id'] for call in marked], list(range(1, 8)))

    def setup_scan(self,results):
        products=[{'product_id':i+1,'phone':str(79000000000+i),'telegram_id':100+i} for i in range(len(results))]
        ns={'ensure_known_user':AsyncMock(),'is_admin':lambda uid:True,'safe_callback_answer':AsyncMock(),'safe_edit':AsyncMock(),
            'normalize_scan_interval':lambda x:0,'normalize_scan_limit':lambda x:0,
            'get_scan_country_scope':AsyncMock(return_value=([],[],[],len(products),'Все')),
            'list_products':AsyncMock(return_value=products),
            'session_manager':NS(verify_account_alive=AsyncMock(side_effect=results)),
            'mark_product_dead_after_failed_check':AsyncMock()}
        state=NS(get_data=AsyncMock(return_value={}),update_data=AsyncMock())
        query=NS(from_user=NS(id=1),message=object())
        return ns,state,query

    async def test_scans_all_accounts_and_separates_frozen_unknown_and_active(self):
        ns,state,q=self.setup_scan([
            {'alive':True,'freeze_status':'active','user_id':100,'phone':'79000000000'},
            {'alive':False,'fatal':True,'freeze_status':'frozen','user_id':101,'phone':'79000000001','error':'Мороз: 25.12.2026'},
            {'alive':False,'fatal':False,'freeze_status':'unknown','user_id':102,'phone':'79000000002'}])
        await run_deep_scan(ns,q,state)
        self.assertEqual(ns['session_manager'].verify_account_alive.await_count,3)
        ns['mark_product_dead_after_failed_check'].assert_awaited_once()
        self.assertEqual(ns['mark_product_dead_after_failed_check'].call_args.args[0]['product_id'],2)
        text=ns['safe_edit'].call_args.args[1]
        for line in ('Без мороза: 1','Заморожены: 1','Не подтверждено: 1'): self.assertIn(line,text)
        self.assertIn('Мороз: 25.12.2026',state.update_data.call_args.kwargs['last_scan_errors'][2])

    async def test_wrong_identity_does_not_remove_or_reassign_product(self):
        ns,state,q=self.setup_scan([{'alive':False,'fatal':True,'freeze_status':'frozen','user_id':999,'phone':'79000000999'}])
        await run_deep_scan(ns,q,state)
        ns['mark_product_dead_after_failed_check'].assert_not_awaited()
        self.assertIn('Несовпадений карточек: 1',ns['safe_edit'].call_args.args[1])

    async def test_exception_does_not_stop_remaining_products(self):
        ns,state,q=self.setup_scan([ConnectionError(),{'alive':True,'freeze_status':'active','user_id':101,'phone':'79000000001'}])
        with self.assertLogs('shopbot.shop_scan',level='ERROR'): await run_deep_scan(ns,q,state)
        self.assertEqual(ns['session_manager'].verify_account_alive.await_count,2)
        ns['mark_product_dead_after_failed_check'].assert_not_awaited()

    async def test_database_error_does_not_erase_telegram_evidence(self):
        ns,state,q=self.setup_scan([{'alive':False,'fatal':True,'freeze_status':'frozen','user_id':100,
                                     'phone':'79000000000','error':'Дата заморозки: 25.12.2026'}])
        ns['mark_product_dead_after_failed_check'].side_effect=RuntimeError('private')
        with self.assertLogs('shopbot.shop_scan',level='INFO') as events:
            await run_deep_scan(ns,q,state)
        saved=state.update_data.call_args.kwargs['last_scan_errors'][1]
        self.assertIn('25.12.2026',saved)
        self.assertIn('Ошибка обработки',saved)
        self.assertNotIn('79000000000',str(events.output))
        self.assertNotIn('private',str(events.output))
        self.assertIn('Заморожены: 1',ns['safe_edit'].call_args.args[1])
        self.assertIn('Не подтверждено: 0',ns['safe_edit'].call_args.args[1])

    async def test_duplicate_launch_is_rejected_and_lock_released(self):
        entered=asyncio.Event(); release=asyncio.Event()
        ns,state,q=self.setup_scan([{'alive':True,'freeze_status':'active','user_id':100,'phone':'79000000000'}])
        async def verify(pid):
            entered.set(); await release.wait()
            return {'alive':True,'freeze_status':'active','user_id':100,'phone':'79000000000'}
        ns['session_manager'].verify_account_alive.side_effect=verify
        task=asyncio.create_task(run_deep_scan(ns,q,state)); await entered.wait()
        await run_deep_scan(ns,q,state)
        self.assertEqual(ns['session_manager'].verify_account_alive.await_count,1)
        self.assertIn('уже выполняется',ns['safe_callback_answer'].call_args.args[1])
        release.set(); await task
        await run_deep_scan(ns,q,state)
        self.assertEqual(ns['session_manager'].verify_account_alive.await_count,2)
