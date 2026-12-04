from __future__ import annotations

import inspect
import json
import tempfile
import unittest
import sys
from pathlib import Path
from unittest.mock import AsyncMock, patch

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
from shopbot.resell import holds, runtime
from shopbot.resell.phone import (
    UnsupportedResellPhoneError,
    normalized_phone_digits,
    require_russian_resell_phone,
    resell_phone_country,
)
from shopbot.resell.presentation import availability_label, admin_availability_label, department_requirements_blockquote
from shopbot.resell.refresher import (
    AccountRequirementError,
    SessionRefresher,
    UnsupportedSourceApiIdError,
    check_contact_count_limit,
    require_supported_source_api_id,
)
from shopbot.resell.reports import (
    PRIVATE_REQUIREMENT_MESSAGE,
    build_batch_error_report_text,
    clean_seller_error,
    public_resell_error,
)


class ResellServicesTests(unittest.IsolatedAsyncioTestCase):
    async def test_hold_payload_uses_department_price(self) -> None:
        department = {"purchase_price": 1.25, "title": "Test department"}
        with patch.object(holds, "get_resell_department", AsyncMock(return_value=department)):
            payload = await holds.get_hold_payload({"resell_department_id": 7}, 3)

        self.assertEqual(
            payload,
            {
                "department_id": 7,
                "department_title": "Test department",
                "account_count": 3,
                "unit_price": 1.25,
                "hold_amount": 3.75,
            },
        )

    async def test_zero_count_does_not_register_hold(self) -> None:
        with patch.object(holds, "add_sales_hold", AsyncMock()) as add_hold:
            await holds.register_hold(1, "batch.zip", 0.0, 0)
        add_hold.assert_not_awaited()

    async def test_register_hold_preserves_existing_event_fields(self) -> None:
        with patch.object(holds, "add_sales_hold", AsyncMock()) as add_hold:
            await holds.register_hold(10, "batch.zip", 2.5, 2)
        add_hold.assert_awaited_once_with(
            10,
            2.5,
            kind="resell_hold",
            note="Resell archive batch.zip: 2 account(s)",
        )

    async def test_seller_lock_is_stable_per_seller(self) -> None:
        self.assertIs(runtime.get_seller_process_lock(101), runtime.get_seller_process_lock(101))
        self.assertIsNot(runtime.get_seller_process_lock(101), runtime.get_seller_process_lock(102))

    async def test_contact_limit_allows_five_and_rejects_six(self) -> None:
        client = AsyncMock(return_value=[1, 2, 3, 4, 5])
        pacer = AsyncMock()
        self.assertEqual(await check_contact_count_limit(client, pacer=pacer), 5)
        pacer.wait_turn.assert_awaited_once_with("contact_count_check")

        client.reset_mock()
        client.return_value = [1, 2, 3, 4, 5, 6]
        with self.assertRaises(AccountRequirementError) as raised:
            await check_contact_count_limit(client)
        self.assertEqual(raised.exception.reason_code, "contact_count_limit")
        self.assertIn("6 контактов", str(raised.exception))

    def test_source_json_accepts_only_api_id_4_8_or_2040(self) -> None:
        accepted = (
            ({"api_id": 4}, 4),
            ({"app_id": 8}, 8),
            ({"app_id": "2040"}, 2040),
            ({"apiId": "4"}, 4),
            ({"client": {"appId": 2040}}, 2040),
            ({"app_id": 8, "app_hash": "test_hash", "device": "iPhone 14 Pro Max", "sdk": "18.7.3", "twoFA": "test_2fa"}, 8),
        )
        for payload, expected in accepted:
            with self.subTest(payload=payload):
                self.assertEqual(require_supported_source_api_id(payload), expected)

        rejected = (None, "", 0, 1, 6, 12345, True, "2040.0", "invalid")
        conflicting = ({"api_id": 4, "app_id": 2040}, {"api_id": 2040, "client": {"app_id": 6}})
        for api_id in rejected:
            payload = {} if api_id is None else {"api_id": api_id}
            with self.subTest(api_id=api_id):
                with self.assertRaises(UnsupportedSourceApiIdError) as raised:
                    require_supported_source_api_id(payload)
                self.assertEqual(raised.exception.status, "unsupported_api_id")
                self.assertIn("api_id 4, 8 или 2040", str(raised.exception))
                self.assertIn("методом «По коду»", str(raised.exception))
        for payload in conflicting:
            with self.subTest(conflicting=payload):
                with self.assertRaises(UnsupportedSourceApiIdError):
                    require_supported_source_api_id(payload)

    def test_source_api_id_is_checked_before_telegram_connection(self) -> None:
        source = inspect.getsource(SessionRefresher._refresh_session)
        api_check_pos = source.index("_source_client_profile_from_json(data)")
        connection_pos = source.index("_open_source_session_with_retries(")
        self.assertLess(api_check_pos, connection_pos)

    def test_refresh_session_accepts_batch_proxy_index(self) -> None:
        signature = inspect.signature(SessionRefresher._refresh_session)
        parameter = signature.parameters.get("proxy_index")
        self.assertIsNotNone(parameter)
        self.assertEqual(parameter.kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertEqual(parameter.default, 0)
        reconnect_parameter = signature.parameters.get("force_proxy_reconnect")
        self.assertIsNotNone(reconnect_parameter)
        self.assertEqual(reconnect_parameter.kind, inspect.Parameter.KEYWORD_ONLY)
        self.assertIs(reconnect_parameter.default, False)
        signature.bind(
            object(),
            "account.session",
            "account.json",
            proxy_index=7,
            force_proxy_reconnect=True,
        )

    def test_resell_proxy_pool_uses_round_robin(self) -> None:
        refresher = SessionRefresher(2040, "hash", str(ROOT_DIR))
        proxies = [
            {"type": "socks5", "host": "proxy-a.example", "port": 1000},
            {"type": "socks5", "host": "proxy-b.example", "port": 1001},
            {"type": "socks5", "host": "proxy-c.example", "port": 1002},
        ]
        refresher.set_proxy(proxies)

        self.assertEqual(refresher._select_proxy_for_index(0)["host"], "proxy-a.example")
        self.assertEqual(refresher._select_proxy_for_index(1)["host"], "proxy-b.example")
        self.assertEqual(refresher._select_proxy_for_index(2)["host"], "proxy-c.example")
        self.assertEqual(refresher._select_proxy_for_index(3)["host"], "proxy-a.example")
        self.assertEqual(refresher._select_proxy_for_index(4)["host"], "proxy-b.example")
        self.assertEqual(refresher._next_proxy_index(0), 1)
        self.assertEqual(refresher._next_proxy_index(1), 2)
        self.assertEqual(refresher._next_proxy_index(2), 3)
        self.assertNotEqual(
            refresher._select_proxy_for_index(2)["host"],
            refresher._select_proxy_for_index(refresher._next_proxy_index(2))["host"],
        )

        refresher.set_proxy([proxies[0]])
        self.assertEqual(refresher._next_proxy_index(7), 7)
        self.assertEqual(refresher._proxy_slot_number(7), 1)


    def test_source_open_tries_every_proxy_slot(self) -> None:
        refresher = SessionRefresher(2040, "hash", str(ROOT_DIR))
        self.assertEqual(refresher._source_open_proxy_indices(0), [None])
        self.assertEqual(refresher._refresh_account_timeout_seconds(), 180)

        refresher.set_proxy([
            {"type": "socks5", "host": "proxy-a.example", "port": 1000},
            {"type": "socks5", "host": "proxy-b.example", "port": 1001},
        ])
        self.assertEqual(refresher._source_open_proxy_indices(0), [0, 1])
        self.assertEqual(refresher._source_open_proxy_indices(1), [1, 2])
        self.assertEqual(refresher._select_proxy_for_index(refresher._source_open_proxy_indices(1)[1])["host"], "proxy-a.example")
        self.assertEqual(refresher._refresh_account_timeout_seconds(), 360)

    def test_deferred_batch_retry_switches_proxy(self) -> None:
        source = inspect.getsource(SessionRefresher.process_zip_batch)
        self.assertIn(
            "retry_proxy_index = self._next_proxy_index(original_proxy_index)",
            source,
        )
        self.assertIn('pass_name="retry_1"', source)
        self.assertIn('pass_name="retry_2"', source)
        self.assertIn("proxy_index=retry_proxy_index", source)
        self.assertIn("force_proxy_reconnect=True", source)
        self.assertIn('"proxy_index": active_proxy_index', source)

    def test_batch_success_is_staged_immediately(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            refresher = SessionRefresher(2040, "hash", temp_dir)
            staging_dir = refresher._create_batch_staging_dir("source.zip")
            session_path = Path(temp_dir) / "new_account.session"
            session_path.write_bytes(b"session-data")
            result = {
                "label": "79991234567",
                "session_arcname": "79991234567.session",
                "json_arcname": "79991234567.json",
                "new_session_path": str(session_path),
                "account": {"phone": "+79991234567", "user_id": 12345},
            }

            refresher._store_staged_batch_result(staging_dir, result, set())

            staged_session = Path(result["staged_session_path"])
            staged_json = Path(result["staged_json_path"])
            self.assertTrue(staged_session.exists())
            self.assertTrue(staged_json.exists())
            self.assertEqual(staged_session.read_bytes(), b"session-data")
            metadata = json.loads(staged_json.read_text(encoding="utf-8"))
            self.assertEqual(metadata["session_file"], "79991234567.session")
            self.assertEqual(metadata["lang_code"], "en")


class ResellPresentationTests(unittest.TestCase):
    def test_status_labels(self) -> None:
        self.assertEqual(availability_label(True), "✅ Открыт")
        self.assertEqual(availability_label(False), "❌ Закрыт")
        self.assertEqual(admin_availability_label(True), "✅ Включён")
        self.assertEqual(admin_availability_label(False), "❌ Выключен")

    def test_department_requirements_are_rendered_as_quote(self) -> None:
        self.assertEqual(
            department_requirements_blockquote('Важно!\nБез СБ < 5'),
            '<blockquote>Важно!\nБез СБ &lt; 5</blockquote>',
        )
        self.assertEqual(department_requirements_blockquote('', fallback='Не указаны'), '<blockquote>Не указаны</blockquote>')
        self.assertEqual(department_requirements_blockquote(''), '')

    def test_internal_error_is_cleaned_for_seller(self) -> None:
        self.assertEqual(
            clean_seller_error("RuntimeError: Cannot send requests while disconnected"),
            "Клиент Telegram отключился во время операции",
        )

    def test_private_requirement_errors_are_hidden_only_from_seller(self) -> None:
        private_results = [
            {"label": "blocked.session", "ok": False, "reason_code": "blocklist_limit", "error": "В аккаунте 5+ человек в чёрном списке"},
            {"label": "chats.session", "ok": False, "reason_code": "chat_count_limit", "error": "В аккаунте 5+ чатов"},
            {"label": "contacts.session", "ok": False, "reason_code": "contact_count_limit", "error": "В аккаунте 6 контактов, допустимо не более 5"},
        ]
        seller_report = build_batch_error_report_text(private_results, audience="seller")
        internal_report = build_batch_error_report_text(private_results, audience="internal")
        self.assertEqual(seller_report.count(PRIVATE_REQUIREMENT_MESSAGE), 3)
        self.assertNotIn("чёрном списке", seller_report)
        self.assertNotIn("6 контактов", seller_report)
        self.assertIn("чёрном списке", internal_report)
        self.assertIn("6 контактов", internal_report)

    def test_spambot_and_davinci_errors_remain_visible(self) -> None:
        for error in (
            "SpamBlock обнаружен",
            "@leomatchbot показал существующую анкету: аккаунт уже использовался",
        ):
            with self.subTest(error=error):
                self.assertEqual(public_resell_error(error), error)

    def test_private_checks_run_before_session_cleanup_and_reauthorization(self) -> None:
        source = inspect.getsource(SessionRefresher._refresh_session)
        blocklist_pos = source.index("check_blocklist_limit(old_client")
        contacts_pos = source.index("check_contact_count_limit(old_client")
        chats_pos = source.index("check_chat_count_limit(old_client")
        cleanup_pos = source.index("_prepare_source_authorizations(old_client")
        reauth_pos = source.index("_authorize_new_session(")
        self.assertLess(blocklist_pos, contacts_pos)
        self.assertLess(contacts_pos, chats_pos)
        self.assertLess(chats_pos, cleanup_pos)
        self.assertLess(cleanup_pos, reauth_pos)


class ResellPhoneTests(unittest.TestCase):
    def test_accepts_russian_mobile_formats(self) -> None:
        self.assertEqual(require_russian_resell_phone("+7 (999) 123-45-67"), "+79991234567")
        self.assertEqual(require_russian_resell_phone("7 999 123 45 67"), "+79991234567")
        self.assertEqual(require_russian_resell_phone("8 999 123 45 67"), "+79991234567")
        self.assertEqual(require_russian_resell_phone("0079991234567"), "+79991234567")

    def test_rejects_kazakhstan_shared_zone_numbers(self) -> None:
        for phone in ("+7 705 123 45 67", "+7 775 123 45 67", "8 707 123 45 67"):
            with self.subTest(phone=phone):
                self.assertEqual(resell_phone_country(phone), "kz")
                with self.assertRaisesRegex(UnsupportedResellPhoneError, "Казахстана"):
                    require_russian_resell_phone(phone)

    def test_rejects_non_russian_and_bad_lengths(self) -> None:
        for phone in ("+998901234567", "+123", "799912345678"):
            with self.subTest(phone=phone):
                self.assertEqual(resell_phone_country(phone), "unsupported")
                with self.assertRaises(UnsupportedResellPhoneError):
                    require_russian_resell_phone(phone)

    def test_normalizer_handles_international_and_domestic_prefixes(self) -> None:
        self.assertEqual(normalized_phone_digits("00 7 999 123 45 67"), "79991234567")
        self.assertEqual(normalized_phone_digits("8 (999) 123-45-67"), "79991234567")


if __name__ == "__main__":
    unittest.main(verbosity=2)
