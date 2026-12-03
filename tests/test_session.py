"""Session tests (needs PySide6 QtCore only, no display)."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ANJS_CATALOG", "sample")

from gui import data
from gui import auth
from gui.checkout import quote
from gui.session import Session
from gui.store import Store


NYC = {"name": "Jane", "line1": "1 Main St", "line2": "", "city": "New York", "state": "NY", "zip": "10031"}
CARD = {"cardholder": "Jane", "brand": "Visa", "last4": "4242", "exp_month": 12, "exp_year": 2030}


class CheckoutTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "store.json")
        self.session = Session(self.store)

    def test_guest_checkout_without_email_is_refused(self):
        self.session.add_to_cart(data.BOOKS[0])
        self.assertIsNone(self.session.checkout(NYC, NYC, CARD))
        self.assertEqual(self.store._data["guest_orders"], [])
        self.assertEqual(len(self.session.cart), 1)

    def test_guest_can_check_out(self):
        book = data.BOOKS[0]
        for guest in (None, data.User(name="Visitor", email="", role="VS")):
            self.session.user = guest
            self.session.add_to_cart(book)
            order = self.session.checkout(NYC, NYC, CARD, "Guest@Example.com")
            self.assertIsNotNone(order)
            self.assertEqual(self.session.cart, [])
        orders = self.store._data["guest_orders"]
        self.assertEqual(len(orders), 2)
        record = orders[0]
        self.assertEqual(record["contact_email"], "guest@example.com")
        self.assertEqual(record["discount_amount"], 0.0)
        expected = quote([book], "VS", "10031")
        self.assertEqual(record["tax_amount"], float(expected.tax_amount))
        self.assertEqual(record["grand_total"], float(expected.grand_total))
        self.assertEqual(record["payment_card"], CARD)
        self.assertNotEqual(orders[0]["number"], orders[1]["number"])
        # nothing attached to any account
        self.assertEqual(self.store._data["users"], {})
        self.assertEqual(self.store._data["orders"], {})
        self.assertEqual(self.session.orders, [])

    def test_guest_orders_in_financial_summary(self):
        self.session.add_to_cart(data.BOOKS[0])
        self.session.checkout(NYC, NYC, CARD, "g@example.com")
        summary = self.store.financial_summary()
        record = self.store._data["guest_orders"][0]
        self.assertEqual(summary["total_orders"], 1)
        self.assertEqual(summary["guest_orders"], 1)
        self.assertEqual(summary["total_sales"], record["total"])
        self.assertEqual(summary["total_tax"], record["tax_amount"])

    def test_old_store_without_guest_orders_loads(self):
        path = Path(self.store.path)
        path.write_text('{"users": {}, "orders": {}}', encoding="utf-8")
        old = Store(path)
        self.assertEqual(old.financial_summary()["guest_orders"], 0)

    def test_member_checkout_unchanged(self):
        user = auth.register(self.store, "Jane", "jane@example.com", "correct horse")
        self.session.sign_in(user)
        self.session.add_to_cart(data.BOOKS[0])
        order = self.session.checkout(NYC, NYC, CARD)
        self.assertIsNotNone(order)
        self.assertEqual(len(self.store.orders_for("jane@example.com")), 1)
        self.assertEqual(self.store._data["guest_orders"], [])
        self.assertEqual(self.store.get_user("jane@example.com")["purchase_count"], 1)

    def test_cart_survives_sign_in(self):
        self.session.add_to_cart(data.BOOKS[0])
        self.session.sign_in(auth.register(self.store, "Jane", "jane@example.com", "correct horse"))
        self.assertEqual(len(self.session.cart), 1)


if __name__ == "__main__":
    unittest.main()
