"""Shipping speeds, authoritative fees, order persistence and checkout UI."""
from __future__ import annotations

import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ANJS_CATALOG", "sample")

from gui import auth  # noqa: E402
from gui.checkout import ReceiptOrder, quote, shipping_option  # noqa: E402
from gui.data import SAMPLE_BOOKS  # noqa: E402
from gui.store import Store  # noqa: E402

NYC = {"name": "Jane", "line1": "1 Main St", "line2": "", "city": "New York", "state": "NY", "zip": "10031"}
OREGON = {**NYC, "state": "OR", "zip": "97201"}
CARD = {"cardholder": "Jane", "brand": "Visa", "last4": "4242", "exp_month": 12, "exp_year": 2099}


class ShippingPricingTests(unittest.TestCase):
    def test_choices_and_fee_are_consistent(self):
        book = [SAMPLE_BOOKS[0]]
        standard = quote(book, "RC", "10031")
        express = quote(book, "RC", "10031", "express")
        priority = quote(book, "RC", "10031", "priority")
        self.assertEqual(standard.shipping_fee, Decimal("0.00"))
        self.assertEqual(express.shipping_fee, Decimal("5.99"))
        self.assertEqual(priority.shipping_fee, Decimal("12.99"))
        self.assertEqual(express.grand_total - standard.grand_total, Decimal("5.99"))
        self.assertEqual(priority.grand_total - standard.grand_total, Decimal("12.99"))
        self.assertEqual(express.tax_amount, standard.tax_amount)
        self.assertEqual(shipping_option("standard")[0], "Standard")

    def test_unknown_method_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown shipping method"):
            quote([SAMPLE_BOOKS[0]], "RC", "10031", "teleport")

    def test_legacy_order_works_without_shipping_fields(self):
        record = {"number": 1, "placed": "2026-01-02", "status": "processing",
                  "progress": 0.15, "book_ids": [1], "total": 14.99}
        receipt = ReceiptOrder.from_record(record)
        self.assertIsNone(receipt.shipping_method)
        self.assertEqual(receipt.shipping_fee, 0.0)


class ShippingStoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "store.json")
        self.email = "jane@example.com"
        auth.register(self.store, "Jane", self.email, "correct horse")
        self.store.update_user(self.email, lambda user: user.__setitem__("balance", 100.0))

    def test_express_shipping_persists_and_charges_balance(self):
        order = self.store.add_order(self.email, [1], {
            "billing_address": OREGON, "shipping_address": OREGON,
            "payment_card": CARD, "shipping_method": "express",
        })
        self.assertEqual(order["shipping_method"], "express")
        self.assertEqual(order["shipping_fee"], 5.99)
        self.assertEqual(order["total"], 14.99)
        self.assertEqual(order["grand_total"], 20.98)
        self.assertEqual(order["overdraft_fine"], 0.0)
        self.assertEqual(self.store.get_user(self.email)["balance"], 79.02)
        reopened = Store(self.store.path)
        receipt = ReceiptOrder.from_record(reopened.orders_for(self.email)[0])
        self.assertEqual((receipt.shipping_method, receipt.shipping_fee), ("express", 5.99))

    def test_shipping_fee_can_cause_overdraft(self):
        self.store.update_user(self.email, lambda user: user.__setitem__("balance", 15.0))
        order = self.store.add_order(self.email, [1], {
            "billing_address": OREGON, "shipping_method": "express",
        })
        self.assertEqual(order["overdraft_fine"], 1.0)
        self.assertEqual(self.store.get_user(self.email)["balance"], -6.98)
        self.assertTrue(self.store.get_user(self.email)["suspended"])

    def test_guest_shipping_fee_saved(self):
        order = self.store.add_guest_order("guest@example.com", [1], {
            "billing_address": OREGON, "shipping_address": OREGON,
            "payment_card": CARD, "shipping_method": "priority",
        })
        self.assertEqual(order["shipping_fee"], 12.99)
        self.assertEqual(order["grand_total"], 27.98)
        self.assertEqual(order["shipping_method"], "priority")
        self.assertIsNone(self.store.get_user("guest@example.com"))

    def test_invalid_shipping_does_not_save_order(self):
        with self.assertRaises(ValueError):
            self.store.add_order(self.email, [1], {"shipping_method": "invalid"})
        self.assertEqual(self.store.orders_for(self.email), [])
        self.assertEqual(self.store.get_user(self.email)["balance"], 100.0)

    def test_member_session_passes_shipping_choice(self):
        from gui.session import Session
        session = Session(self.store)
        session.sign_in(auth.authenticate_password(self.store, self.email, "correct horse"))
        session.add_to_cart(SAMPLE_BOOKS[0])
        order = session.checkout(OREGON, OREGON, CARD, shipping_method="priority")
        self.assertIsNotNone(order)
        self.assertEqual(order.shipping_method, "priority")
        self.assertEqual(order.grand_total, 27.98)
        self.assertTrue(session.signed_in)

    def test_guest_session_passes_shipping_choice(self):
        from gui.session import Session
        session = Session(self.store)
        session.add_to_cart(SAMPLE_BOOKS[0])
        order = session.checkout(OREGON, OREGON, CARD, "guest@example.com", "express")
        self.assertEqual(order.shipping_method, "express")
        self.assertEqual(order.shipping_fee, 5.99)
        self.assertEqual(order.grand_total, 20.98)
        self.assertFalse(session.signed_in)


class ShippingGuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_express_option_shown_in_confirmation_and_saved(self):
        from gui.app import MainWindow
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Store(Path(tmp.name) / "store.json")
        win = MainWindow(store)
        self.addCleanup(win.close)
        win.show()
        win.session.sign_in(auth.register(store, "Jane", "jane@example.com", "correct horse"))
        store.update_user("jane@example.com", lambda user: user.__setitem__("balance", 100.0))
        win.session.add_to_cart(SAMPLE_BOOKS[0])
        win.shell.show_tab("cart")
        cart = win.shell.cart
        cart.checkout.click()
        details = cart.details
        self.assertEqual(details.shipping_method.currentData(), "standard")
        index = details.shipping_method.findData("express")
        self.assertGreaterEqual(index, 0)
        details.shipping_method.setCurrentIndex(index)
        details.shipping.set_address(OREGON)
        details.card_name.setText("Jane")
        details.card_number.setText("4242 4242 4242 4242")
        details.exp_month.setText("12")
        details.exp_year.setText("2099")
        details.cvv.setText("123")
        details.continue_btn.click()
        self.assertEqual(cart.step, "confirm")
        self.assertEqual(cart.confirm._quote.shipping_fee, Decimal("5.99"))
        self.assertEqual(cart.confirm._quote.grand_total, Decimal("20.98"))
        cart.confirm.place_btn.click()
        self.assertEqual(store.orders_for("jane@example.com")[0]["shipping_method"], "express")
        self.assertEqual(store.orders_for("jane@example.com")[0]["shipping_fee"], 5.99)


if __name__ == "__main__":
    unittest.main()
