import unittest
from unittest.mock import patch
from shopbot.vault_config import load_settings


class VaultConfigTests(unittest.TestCase):
    def test_first_admin_keeps_configured_order(self):
        for ids in ('99,12,34', [99,12,34]):
            raw = {'BOT_TOKEN':'test','ADMIN_IDS':ids,'API_ID':2040,'API_HASH':'hash','LOG_CHANNEL_ID':'-1001234567890'}
            with patch('shopbot.vault_config._load_raw_config',return_value=raw), patch.dict('os.environ',{},clear=True):
                settings=load_settings()
            self.assertEqual(settings.primary_admin_id,99)
            self.assertEqual(settings.log_channel_id,-1001234567890)

    def test_old_subscription_and_payment_settings_are_ignored(self):
        raw = {'BOT_TOKEN':'test', 'ADMIN_IDS':'12,34', 'API_ID':'2040', 'API_HASH':'hash',
               'REQUIRED_CHANNEL_ENABLED':True, 'RESELL_REQUIRED_CHANNEL_ENABLED':True,
               'CRYPTOPAY_TOKEN':'unused'}
        with patch('shopbot.vault_config._load_raw_config', return_value=raw), patch.dict('os.environ', {}, clear=True):
            settings = load_settings()
        self.assertEqual(settings.admin_ids, {12,34})
        self.assertFalse(hasattr(settings, 'required_channel_enabled'))
        self.assertFalse(hasattr(settings, 'cryptopay_token'))

    def test_missing_settings_error_never_requests_subscription(self):
        with patch('shopbot.vault_config._load_raw_config', return_value={}), patch.dict('os.environ', {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, 'BOT_TOKEN, ADMIN_IDS, API_ID, API_HASH'):
                load_settings()
