"""Issue #12: new accounts and existing stores have customer balances."""
import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ANJS_CATALOG", "sample")

from gui.store import Store


class CustomerBalanceFieldsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "store.json"

    def test_new_registered_customer_starts_at_zero(self):
        store = Store(self.path)
        store.add_user({"email": "new@example.com", "name": "New Customer"})
        self.assertEqual(store.get_user("new@example.com")["balance"], 0.0)

    def test_old_account_gains_balance_and_keeps_other_data(self):
        previous = {
            "users": {
                "old@example.com": {
                    "email": "old@example.com", "name": "Old Customer",
                    "role": "RC", "hash": "existing-password-hash",
                    "face_templates": [[0.1] * 128],
                }
            },
            "orders": {}, "next_order": 1001,
        }
        self.path.write_text(json.dumps(previous), encoding="utf-8")

        store = Store(self.path)
        user = store.get_user("old@example.com")
        self.assertEqual(user["balance"], 0.0)
        self.assertEqual(user["hash"], "existing-password-hash")
        self.assertEqual(user["face_templates"], [[0.1] * 128])
        self.assertEqual(json.loads(self.path.read_text())["users"]["old@example.com"]["balance"], 0.0)

    def test_existing_balance_is_not_reset(self):
        previous = {
            "users": {"vip@example.com": {
                "email": "vip@example.com", "name": "VIP", "role": "VC", "balance": 19.50
            }},
            "orders": {}, "next_order": 1001,
        }
        self.path.write_text(json.dumps(previous), encoding="utf-8")
        store = Store(self.path)
        self.assertEqual(store.get_user("vip@example.com")["balance"], 19.50)

    def test_super_user_does_not_need_customer_balance(self):
        previous = {
            "users": {"admin@example.com": {
                "email": "admin@example.com", "name": "Admin", "role": "SU"
            }},
            "orders": {}, "next_order": 1001,
        }
        self.path.write_text(json.dumps(previous), encoding="utf-8")
        store = Store(self.path)
        self.assertNotIn("balance", store.get_user("admin@example.com"))


if __name__ == "__main__":
    unittest.main()
