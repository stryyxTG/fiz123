import ast
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from shopbot import proxy_utils as utils, proxy_store as store
from shopbot.proxy_policy import ProxyRequiredError

class ProxyRequiredTests(unittest.TestCase):
    def test_missing_invalid_and_unknown_proxy_never_create_client(self):
        for proxy in (None,{},[],{'type':'unknown','host':'localhost','port':1080},
                      {'type':'socks5','host':'localhost','port':0}):
            with patch.object(utils,'TelegramClient') as client:
                with self.assertRaises(ProxyRequiredError):
                    utils.build_telegram_client('test.session',2040,'test',proxy)
                client.assert_not_called()

    def test_corrupt_proxy_file_cannot_produce_direct_client(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'proxy.json'; path.write_text('{broken')
            with patch.object(store,'PROXY_PATH',path),patch.object(utils,'TelegramClient') as client:
                with self.assertRaises(ProxyRequiredError):
                    utils.build_telegram_client('test.session',2040,'test',store.load_global_proxy())
                client.assert_not_called()

    def test_valid_proxy_is_forwarded_to_telethon(self):
        proxy={'type':'socks5','host':'localhost','port':1080,'username':'test','password':'test'}
        with patch.object(utils,'_load_socks_module'),patch.object(utils,'TelegramClient') as client:
            utils.build_telegram_client('test.session',2040,'test',proxy)
        self.assertEqual(client.call_args.kwargs['proxy']['addr'],'localhost')
        self.assertEqual(client.call_args.kwargs['proxy']['port'],1080)

    def test_opentele_proxy_options_require_proxy(self):
        with self.assertRaises(ProxyRequiredError): utils.telegram_client_proxy_kwargs(None)

    def test_installer_proxy_patch_is_idempotent(self):
        root=Path(__file__).resolve().parent.parent
        patcher=runpy.run_path(str(root/'tools/install_shop_freeze_fix.py'))['patched_proxy']
        for filename,kind in [('proxy_utils.py','utils'),('resell/refresher.py','refresher'),('app.py','app')]:
            source=(root/'shopbot'/filename).read_text(encoding='utf-8')
            once=patcher(source,kind); twice=patcher(once,kind)
            self.assertEqual(ast.dump(ast.parse(once)),ast.dump(ast.parse(twice)))
