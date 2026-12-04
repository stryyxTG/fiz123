import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

from shopbot import session_flow


class _FakeClient:
    def __init__(self):
        self.log_out = AsyncMock()
        self.disconnect = AsyncMock()
        self.calls = []

    async def is_user_authorized(self):
        return True

    async def __call__(self, request):
        self.calls.append(request)
        raise AssertionError("A single-session logout must not reset authorizations")


class SessionTerminationTests(unittest.IsolatedAsyncioTestCase):
    async def test_logout_and_delete_session_path_only_logs_out_selected_session(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            session_path = Path(temp_dir) / "selected.session"
            json_path = Path(temp_dir) / "selected.json"
            session_path.write_bytes(b"session")
            json_path.write_text("{}", encoding="utf-8")

            manager = session_flow.ShopSessionManager(SimpleNamespace())
            client = _FakeClient()
            manager._build_client = lambda *_args, **_kwargs: client
            manager._load_client_metadata = lambda *_args, **_kwargs: {}
            manager._connect_with_backoff = AsyncMock()

            async def run_once(awaitable, **_kwargs):
                return await awaitable

            manager._run_once = run_once

            original_compat = session_flow.ensure_telethon_compatible_session_file
            original_proxy = session_flow.load_global_proxy
            session_flow.ensure_telethon_compatible_session_file = lambda path: path
            session_flow.load_global_proxy = lambda: None
            try:
                removed = await manager.logout_and_delete_session_path(session_path, label="market_purchase=10")
            finally:
                session_flow.ensure_telethon_compatible_session_file = original_compat
                session_flow.load_global_proxy = original_proxy

            self.assertTrue(removed)
            client.log_out.assert_awaited_once()
            client.disconnect.assert_awaited_once()
            self.assertEqual(client.calls, [])
            self.assertFalse(session_path.exists())
            self.assertFalse(json_path.exists())


if __name__ == "__main__":
    unittest.main()
