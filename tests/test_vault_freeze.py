import unittest
from datetime import datetime, timezone
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

from shopbot.session_flow import ShopSessionManager, format_freeze_error


class FreezeTests(unittest.IsolatedAsyncioTestCase):
    async def test_timestamp_from_telegram_is_formatted_with_explicit_timezone(self):
        stamp = int(datetime(2026,12,25,0,0,tzinfo=timezone.utc).timestamp())
        client=AsyncMock(return_value=NS(config={'freeze_since_date':stamp}))
        manager=ShopSessionManager(NS())
        # Use a real await wrapper so the fake client coroutine is consumed.
        async def run(awaitable): return await awaitable
        manager._run_once=run
        result=await manager._check_account_freeze_status(client)
        self.assertEqual(result['freeze_since'],stamp)
        self.assertEqual(result['freeze_status'],'frozen')
        self.assertIn('25.12.2026 05:00:00 (UTC+5)',result['error'])

    async def test_frozen_rpc_without_timestamp_reports_missing_date(self):
        result=ShopSessionManager._verification_exception_result(RuntimeError('FROZEN_METHOD_INVALID'))
        self.assertTrue(result['fatal'])
        self.assertIn('Telegram не сообщил дату',result['error'])

    async def test_unusable_dates_do_not_become_detection_time(self):
        for stamp in (None,0,-1,'invalid',1e100):
            self.assertIn('Telegram не сообщил дату',format_freeze_error({'freeze_since':stamp}))

    async def test_network_error_is_unknown_not_frozen(self):
        manager=ShopSessionManager(NS())
        async def run(awaitable): return await awaitable
        manager._run_once=run
        result=await manager._check_account_freeze_status(AsyncMock(side_effect=ConnectionError()))
        self.assertEqual(result,{'freeze_status':'unknown'})
