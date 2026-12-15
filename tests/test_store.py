import sqlite3
import tempfile
import unittest
from pathlib import Path

from puesto.store import Store, month_of, next_month_start


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.path = Path(self.tmp.name) / "t.db"
        self.store = Store(self.path)

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_raw_key_is_never_stored(self):
        raw, key = self.store.create_key("Acme", "free", "a@example.com")
        self.assertTrue(raw.startswith("pk_"))
        self.assertGreater(len(raw), 30)
        db = sqlite3.connect(self.path)
        dump = "\n".join(db.iterdump())
        db.close()
        self.assertNotIn(raw, dump)
        self.assertIn(raw[:10], dump)
        self.assertEqual(self.store.find_key(raw).id, key.id)

    def test_find_rejects_unknown_and_foreign_formats(self):
        self.store.create_key("Acme", "free")
        self.assertIsNone(self.store.find_key("pk_nope"))
        self.assertIsNone(self.store.find_key("sk-something"))

    def test_revoke_and_plan_change(self):
        raw, key = self.store.create_key("Acme", "free")
        self.store.set_plan(key.id, "pro")
        self.store.revoke(key.id)
        found = self.store.find_key(raw)
        self.assertEqual(found.plan, "pro")
        self.assertFalse(found.active)

    def test_only_counted_calls_use_quota(self):
        _, key = self.store.create_key("Acme", "free")
        ts = 1_800_000_000.0
        ok = self.store.start_call(key.id, "a", ts)
        self.store.finish_call(ok, "ok", True, 10, 5, 30)
        failed = self.store.start_call(key.id, "a", ts + 1)
        self.store.finish_call(failed, "error", False)
        month = month_of(ts)
        self.assertEqual(self.store.counted_in_month(key.id, month), 1)
        self.assertEqual(self.store.calls_since(key.id, ts - 1), 2)
        self.assertEqual(self.store.tokens_in_month(month), 15)
        report = self.store.report(month)[0]
        self.assertEqual((report["charged"], report["not_charged"]), (1, 1))

    def test_month_rollover(self):
        self.assertEqual(next_month_start(1_796_083_200.0), "2027-01-01")  # 2026-12-01
        self.assertEqual(next_month_start(1_780_272_000.0), "2026-07-01")  # 2026-06-01


if __name__ == "__main__":
    unittest.main()
