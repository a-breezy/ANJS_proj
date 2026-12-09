"""Issue #12: purchase deductions, the $1 fine, and suspension."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ANJS_CATALOG", "sample")

from gui.data import BOOKS
from gui.store import Store


class CustomerBalanceCheckoutTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "store.json"
        self.store = Store(self.path)
        self.email = "balance@example.com"
        self.store.add_user({"name": "Balance Tester", "email": self.email})
        self.book = min(BOOKS, key=lambda book: book.price)

    def test_enough_money_deducts_price_without_fine(self):
        self.store.update_user(self.email, lambda r: r.__setitem__("balance", 100.0))
        order = self.store.add_order(self.email, [self.book.id])
        user = self.store.get_user(self.email)
        self.assertEqual(order["overdraft_fine"], 0.0)
        self.assertEqual(user["balance"], round(100.0 - order["total"], 2))
        self.assertFalse(user.get("suspended", False))

    def test_exact_balance_has_no_fine(self):
        self.store.update_user(self.email, lambda r: r.__setitem__("balance", self.book.price))
        order = self.store.add_order(self.email, [self.book.id])
        self.assertEqual(order["overdraft_fine"], 0.0)
        self.assertEqual(self.store.get_user(self.email)["balance"], 0.0)
        self.assertFalse(self.store.get_user(self.email).get("suspended", False))

    def test_insufficient_money_charges_exactly_one_dollar(self):
        starting = round(self.book.price - 0.50, 2)
        self.store.update_user(self.email, lambda r: r.__setitem__("balance", starting))
        order = self.store.add_order(self.email, [self.book.id])
        user = self.store.get_user(self.email)
        self.assertEqual(order["overdraft_fine"], 1.0)
        self.assertEqual(user["balance"], -1.50)
        self.assertTrue(user["suspended"])
        self.assertEqual(len(self.store.orders_for(self.email)), 1)

    def test_new_user_with_zero_balance_is_suspended_after_purchase(self):
        order = self.store.add_order(self.email, [self.book.id])
        user = self.store.get_user(self.email)
        self.assertEqual(order["overdraft_fine"], 1.0)
        self.assertEqual(user["balance"], round(-order["total"] - 1.0, 2))
        self.assertTrue(user["suspended"])

    def test_vip_discount_is_applied_before_balance_deduction(self):
        self.store.set_role(self.email, "VC")
        discounted = round(self.book.price * 0.9, 2)
        self.store.update_user(self.email, lambda r: r.__setitem__("balance", discounted))
        order = self.store.add_order(self.email, [self.book.id])
        user = self.store.get_user(self.email)
        self.assertEqual(order["total"], discounted)
        self.assertEqual(order["overdraft_fine"], 0.0)
        self.assertEqual(user["balance"], 0.0)
        self.assertFalse(user.get("suspended", False))

    def test_balance_and_suspension_are_saved_to_json(self):
        self.store.add_order(self.email, [self.book.id])
        reopened = Store(self.path)
        user = reopened.get_user(self.email)
        self.assertEqual(user["balance"], round(-self.book.price - 1.0, 2))
        self.assertTrue(user["suspended"])

    def test_guest_checkout_does_not_get_a_customer_fine(self):
        order = self.store.add_order("guest", [self.book.id])
        self.assertEqual(order["overdraft_fine"], 0.0)
        self.assertIsNone(self.store.get_user("guest"))


if __name__ == "__main__":
    unittest.main()
