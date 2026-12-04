import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from shopbot import app, db
from shopbot.keyboards import admin_market_kb, main_menu_kb


class MarketTwoFactorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_path = db.DB_PATH
        db.DB_PATH = Path(self.temp_dir.name) / "market-2fa.db"
        await db.init_db()

    async def asyncTearDown(self):
        db.DB_PATH = self.old_db_path
        self.temp_dir.cleanup()

    async def test_market_refresher_uses_only_market_2fa_policy(self):
        self.assertEqual(await app.get_market_reauth_2fa_config(), ("keep", ""))

        await app.set_market_reauth_2fa_config(mode="set", password="market-secret")
        refresher = await app.build_market_session_refresher(self.temp_dir.name)
        self.assertEqual(refresher.target_2fa_password, "market-secret")
        self.assertFalse(refresher.remove_2fa_after_reauth)

        await app.set_market_reauth_2fa_config(mode="remove")
        refresher = await app.build_market_session_refresher(self.temp_dir.name)
        self.assertEqual(refresher.target_2fa_password, "")
        self.assertTrue(refresher.remove_2fa_after_reauth)

        await app.set_market_reauth_2fa_config(mode="keep")
        refresher = await app.build_market_session_refresher(self.temp_dir.name)
        self.assertEqual(refresher.target_2fa_password, "")
        self.assertFalse(refresher.remove_2fa_after_reauth)

        with self.assertRaisesRegex(ValueError, "invalid_market_2fa_mode"):
            await app.set_market_reauth_2fa_config(mode="resell", password="must-not-be-used")

    async def test_market_button_is_disabled_for_everyone(self):
        self.assertTrue(await db.is_market_button_visible())
        await db.set_market_button_visible(False)
        self.assertFalse(await db.is_market_button_visible())

        public_callbacks = [button.callback_data for row in main_menu_kb(False, show_market_button=False).inline_keyboard for button in row]
        admin_callbacks = [button.callback_data for row in main_menu_kb(True, show_market_button=True).inline_keyboard for button in row]
        self.assertNotIn("market_home", public_callbacks)
        self.assertNotIn("market_home", admin_callbacks)

        toggle_button = admin_market_kb(button_visible=False).inline_keyboard[0][0]
        self.assertEqual(toggle_button.callback_data, "admin_market_button_toggle")
        self.assertEqual(toggle_button.text, "Отображать кнопку Маркет")

    def test_market_withdraw_archives_keep_account_pairs_together(self):
        previous_limit = app.MARKET_WITHDRAW_ARCHIVE_MAX_BYTES
        try:
            app.MARKET_WITHDRAW_ARCHIVE_MAX_BYTES = 10
            products = []
            for product_id in (1, 2):
                session_path = Path(self.temp_dir.name) / f"{product_id}.session"
                json_path = Path(self.temp_dir.name) / f"{product_id}.json"
                session_path.write_bytes(b"s" * 6)
                json_path.write_bytes(b"j" * 2)
                products.append(
                    {
                        "product_id": product_id,
                        "phone": f"7999000000{product_id}",
                        "session_path": str(session_path),
                        "json_path": str(json_path),
                    }
                )

            parts = app.split_market_withdraw_products(products)
            self.assertEqual([[int(item["product_id"]) for item in part] for part in parts], [[1], [2]])
        finally:
            app.MARKET_WITHDRAW_ARCHIVE_MAX_BYTES = previous_limit

    async def test_market_code_upload_applies_set_remove_or_keep_without_resell_setting(self):
        calls = []

        async def fake_set(client, flow, target_password, current_password, *, pacer):
            calls.append(("set", client, flow, target_password, current_password, pacer))
            return True

        async def fake_remove(client, current_password, *, pacer):
            calls.append(("remove", client, current_password, pacer))
            return True

        original_set = app.apply_resell_config_2fa
        original_remove = app.remove_account_2fa
        app.apply_resell_config_2fa = fake_set
        app.remove_account_2fa = fake_remove
        flow = SimpleNamespace(client=object())
        pacer = object()
        try:
            await app.set_market_reauth_2fa_config(mode="set", password="market-secret")
            self.assertEqual(
                await app.apply_market_reauth_2fa_to_flow(flow, "source-secret", pacer=pacer),
                "market-secret",
            )
            self.assertEqual(calls[-1][0], "set")
            self.assertEqual(calls[-1][3:5], ("market-secret", "source-secret"))

            await app.set_market_reauth_2fa_config(mode="remove")
            self.assertEqual(
                await app.apply_market_reauth_2fa_to_flow(flow, "source-secret", pacer=pacer),
                "",
            )
            self.assertEqual(calls[-1][0], "remove")
            self.assertEqual(calls[-1][2], "source-secret")

            await app.set_market_reauth_2fa_config(mode="keep")
            self.assertEqual(
                await app.apply_market_reauth_2fa_to_flow(flow, "source-secret", pacer=pacer),
                "source-secret",
            )
            self.assertEqual(len(calls), 2)
        finally:
            app.apply_resell_config_2fa = original_set
            app.remove_account_2fa = original_remove

    def test_market_metadata_never_falls_back_to_buyback_password(self):
        original_resell_password = app.settings.resell_2fa_password
        app.settings.resell_2fa_password = "buyback-secret"
        me = SimpleNamespace(id=1001, phone="79990001122", username="market_user", first_name="Market")
        flow = SimpleNamespace(metadata={})
        try:
            removed_metadata = app.build_resell_code_metadata(
                me,
                flow,
                "1001.session",
                "source-secret",
                configured_2fa_password="",
            )
            self.assertNotIn("twoFA", removed_metadata)
            self.assertNotIn("twofa_password", removed_metadata)

            market_metadata = app.build_resell_code_metadata(
                me,
                flow,
                "1001.session",
                "source-secret",
                configured_2fa_password="market-secret",
            )
            self.assertEqual(market_metadata["twoFA"], "market-secret")
            self.assertEqual(market_metadata["twofa_password"], "market-secret")
        finally:
            app.settings.resell_2fa_password = original_resell_password


if __name__ == "__main__":
    unittest.main()
