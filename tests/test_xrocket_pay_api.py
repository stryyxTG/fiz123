import unittest
from unittest.mock import AsyncMock, patch

from shopbot import app


class XrocketPayTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.invoice = {
            "invoice_id": "invoice-1", "client_invoice_id": "payapi-1-abc",
            "user_id": 1, "amount": 10.15, "credit_amount": 10.0,
            "asset": "USDT", "created_at": "2020-01-01T00:00:00+00:00",
        }

    async def test_paid_invoice_is_verified_then_credited_even_after_local_expiry(self):
        response = {"ok": True, "result": {
            "id": "invoice-1", "clientInvoiceId": "payapi-1-abc", "status": "paid", "priceCurrency": "USDT", "priceAmount": "10.15",
        }}
        with patch.object(app, "call_xrocket_pay", new_callable=AsyncMock, return_value=response) as call, \
             patch.object(app, "process_xrocket_topup", new_callable=AsyncMock, return_value=(True, 10.0)) as credit, \
             patch.object(app, "log_purchase", new_callable=AsyncMock):
            result = await app.sync_xrocket_invoice(self.invoice)
        call.assert_awaited_once_with("GET", "/api/v1/invoice", query={"invoiceId": "invoice-1"})
        credit.assert_awaited_once_with("invoice-1", 1, 10.0)
        self.assertEqual(result["state"], "credited")

    async def test_incorrect_currency_or_amount_never_credits(self):
        for currency, amount in [("BTC", "10.15"), ("USDT", "1.00")]:
            response = {"ok": True, "result": {
                "id": "invoice-1", "clientInvoiceId": "payapi-1-abc", "status": "paid", "priceCurrency": currency, "priceAmount": amount,
            }}
            with self.subTest(currency=currency, amount=amount), \
                 patch.object(app, "call_xrocket_pay", new_callable=AsyncMock, return_value=response), \
                 patch.object(app, "process_xrocket_topup", new_callable=AsyncMock) as credit, \
                 patch.object(app, "mark_xrocket_invoice_status", new_callable=AsyncMock):
                result = await app.sync_xrocket_invoice(self.invoice)
                self.assertEqual(result["state"], "invalid")
                credit.assert_not_awaited()

    async def test_legacy_invoice_uses_legacy_credentials_and_endpoint(self):
        self.invoice["client_invoice_id"] = "aqurabot-legacy"
        with patch.object(app, "call_xrocket_pay", new_callable=AsyncMock, return_value={"ok": False}) as call:
            result = await app.sync_xrocket_invoice(self.invoice)
        call.assert_awaited_once_with("GET", "/tg-invoices/invoice-1", legacy=True)
        self.assertEqual(result["state"], "api_error")
