"""Automated tests for bookstore accounts, orders and VIP rules."""

import tempfile
import unittest
from pathlib import Path

from gui.data import BOOKS
from gui.store import Store, FIRST_ORDER_NUMBER


class TestStore(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

        self.path = Path(self.temp_dir.name) / "store.json"
        self.store = Store(self.path)

        self.email = "customer@example.com"
        self.store.add_user({
            "name": "Test Customer",
            "email": self.email,
        })

        self.book = min(BOOKS, key=lambda book: book.price)
        self.store.update_user(self.email, lambda r: r.__setitem__("balance", 10000.0))  # fixture funds

    def test_new_customer_has_registered_role(self):
        user = self.store.get_user(self.email)
        self.assertEqual(user["role"], "RC")

    def test_new_customer_has_zero_purchases(self):
        user = self.store.get_user(self.email)
        self.assertEqual(user["purchase_count"], 0)
        self.assertEqual(user["total_spent"], 0.0)

    def test_duplicate_account_rejected(self):
        with self.assertRaises(KeyError):
            self.store.add_user({
                "name": "Duplicate Customer",
                "email": self.email,
            })

    def test_duplicate_email_case_insensitive(self):
        with self.assertRaises(KeyError):
            self.store.add_user({
                "name": "Duplicate Customer",
                "email": self.email.upper(),
            })

    def test_unknown_customer_returns_none(self):
        self.assertIsNone(
            self.store.get_user("unknown@example.com")
        )

    def test_email_normalization(self):
        user = self.store.get_user(
            "  CUSTOMER@EXAMPLE.COM  "
        )
        self.assertIsNotNone(user)
        self.assertEqual(user["email"], self.email)

    def test_registered_customer_no_discount(self):
        order = self.store.add_order(
            self.email, [self.book.id]
        )
        self.assertEqual(order["discount_amount"], 0.0)
        self.assertAlmostEqual(
            order["total"], self.book.price, places=2
        )

    def test_purchase_count_updated(self):
        self.store.add_order(self.email, [self.book.id])

        user = self.store.get_user(self.email)
        self.assertEqual(user["purchase_count"], 1)

    def test_total_spent_updated(self):
        order = self.store.add_order(
            self.email, [self.book.id]
        )

        user = self.store.get_user(self.email)
        self.assertAlmostEqual(
            user["total_spent"], order["total"], places=2
        )

    def test_three_purchases_do_not_promote(self):
        self.assertLessEqual(self.book.price * 3, 200)

        for _ in range(3):
            self.store.add_order(
                self.email, [self.book.id]
            )

        self.assertEqual(
            self.store.get_user(self.email)["role"], "RC"
        )

    def test_fourth_purchase_promotes_to_vip(self):
        self.assertLessEqual(self.book.price * 4, 200)

        for _ in range(4):
            self.store.add_order(
                self.email, [self.book.id]
            )

        self.assertEqual(
            self.store.get_user(self.email)["role"], "VC"
        )

    def test_spending_over_200_promotes_to_vip(self):
        quantity = int(200 / self.book.price) + 1

        order = self.store.add_order(
            self.email, [self.book.id] * quantity
        )

        self.assertGreater(order["total"], 200)
        self.assertEqual(
            self.store.get_user(self.email)["role"], "VC"
        )

    def test_spending_below_200_does_not_promote(self):
        quantity = int(199 / self.book.price)
        self.assertGreater(quantity, 0)

        order = self.store.add_order(
            self.email, [self.book.id] * quantity
        )

        self.assertLess(order["total"], 200)
        self.assertEqual(
            self.store.get_user(self.email)["role"], "RC"
        )

    def test_vip_receives_ten_percent_discount(self):
        quantity = int(200 / self.book.price) + 1

        self.store.add_order(
            self.email, [self.book.id] * quantity
        )

        order = self.store.add_order(
            self.email, [self.book.id]
        )

        expected_discount = round(self.book.price * 0.10, 2)
        expected_total = round(
            self.book.price - expected_discount, 2
        )

        self.assertEqual(
            order["discount_amount"], expected_discount
        )
        self.assertEqual(order["total"], expected_total)

    def test_first_order_number(self):
        order = self.store.add_order(
            self.email, [self.book.id]
        )
        self.assertEqual(order["number"], FIRST_ORDER_NUMBER)

    def test_order_numbers_increment(self):
        first = self.store.add_order(
            self.email, [self.book.id]
        )
        second = self.store.add_order(
            self.email, [self.book.id]
        )

        self.assertEqual(
            second["number"], first["number"] + 1
        )

    def test_order_history(self):
        order = self.store.add_order(
            self.email, [self.book.id]
        )

        self.assertEqual(
            self.store.orders_for(self.email), [order]
        )

    def test_customer_without_orders(self):
        self.assertEqual(
            self.store.orders_for(self.email), []
        )

    def test_guest_order_has_no_discount(self):
        order = self.store.add_order(
            "guest", [self.book.id]
        )

        self.assertEqual(order["discount_amount"], 0.0)
        self.assertAlmostEqual(
            order["total"], self.book.price, places=2
        )
        self.assertIsNone(self.store.get_user("guest"))

    def test_account_persistence(self):
        reopened_store = Store(self.path)

        self.assertIsNotNone(
            reopened_store.get_user(self.email)
        )
        self.assertEqual(
            reopened_store.get_user(self.email)["role"],
            "RC"
        )

    def test_order_persistence(self):
        order = self.store.add_order(
            self.email, [self.book.id]
        )

        reopened_store = Store(self.path)

        self.assertEqual(
            reopened_store.orders_for(self.email), [order]
        )


if __name__ == "__main__":
    unittest.main()
