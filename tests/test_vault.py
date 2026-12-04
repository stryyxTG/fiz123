import concurrent.futures
import tempfile
import unittest
from pathlib import Path
from shopbot import vault_db as db


class VaultTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.original = db.DB_PATH
        db.DB_PATH = Path(self.temp.name)/'test.db'
        db.init()

    def tearDown(self):
        db.DB_PATH = self.original
        self.temp.cleanup()

    def test_permanent_password_grants_multiple_users(self):
        supplied = db.current_password()
        with concurrent.futures.ThreadPoolExecutor() as pool:
            results = list(pool.map(lambda uid: db.grant(uid,'name',supplied), range(10,20)))
        self.assertEqual(sum(results),10)
        self.assertEqual(supplied,db.current_password())
        self.assertEqual(len(db.users()),10)

    def test_configured_password_replaces_old_password_and_survives_init(self):
        db.set_password('test-fixed-password')
        db.init()
        self.assertEqual(db.current_password(),'test-fixed-password')
        self.assertFalse(db.grant(42,'tester','wrong'))
        self.assertTrue(db.grant(42,'tester','test-fixed-password'))

    def test_parallel_allocation_never_duplicates(self):
        for n in range(10): db.add(str(79000000000+n),'fake.session')
        with concurrent.futures.ThreadPoolExecutor() as pool:
            results = list(pool.map(db.allocate,range(20)))
        allocated = [r['id'] for r in results if r]
        self.assertEqual(len(allocated),10)
        self.assertEqual(len(set(allocated)),10)
        self.assertFalse(db.listing())

    def test_history_and_revocation(self):
        db.grant(42,'tester',db.current_password())
        self.assertTrue(db.add('+79990000000','fake.session'))
        self.assertFalse(db.add('79990000000','other.session'))
        a=db.allocate(42)
        db.event(a['id'],'code_at')
        self.assertTrue(db.get(a['id'])['code_at'])
        self.assertEqual(db.get(a['id'])['username'],'tester')
        db.revoke(42)
        self.assertFalse(db.has_access(42))
        self.assertEqual(db.get(a['id'])['username'],'tester')
        self.assertEqual(len(db.listing('mine',42)),1)
