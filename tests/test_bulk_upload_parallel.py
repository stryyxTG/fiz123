import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from shopbot import app


class BulkUploadParallelTests(unittest.IsolatedAsyncioTestCase):
    def test_exact_json_filename_wins_over_shared_numeric_alias(self):
        lookup = {}
        exact = {"user_id": 111111}
        other = {"user_id": 222222}
        app.metadata_lookup_put(lookup, "Alpha-12345.session.JSON", exact)
        app.metadata_lookup_put(lookup, "Backup-12345.json", other)
        self.assertIs(app.find_metadata_for_session("tmp.session", lookup, "ALPHA-12345.SESSION"), exact)
        self.assertIs(app.find_metadata_for_session("tmp.session", lookup, "Backup-12345.session"), other)

    async def test_checks_are_limited_to_ten_and_duplicates_keep_upload_order(self):
        active = 0
        peak = 0

        async def verify(path):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01 if path != "0" else 0.03)
            active -= 1
            phone = "79990000001" if path in {"0", "1"} else f"79990000{int(path):03d}"
            return {"alive": True, "phone": phone, "session_path": path}

        paths = [str(i) for i in range(15)]
        with patch.object(app.session_manager, "verify_session_file_alive", side_effect=verify), \
             patch.object(app, "find_duplicate_product_for_identity", new_callable=AsyncMock, return_value=None):
            prepared, errors = await app.prepare_bulk_sessions_for_creation({"bulk_sessions": paths}, 1)

        self.assertEqual(peak, 10)
        self.assertEqual(errors, [])
        self.assertEqual([item["idx"] for item in prepared], list(range(1, 16)))
        self.assertEqual(prepared[1]["duplicate_source_idx"], 1)
