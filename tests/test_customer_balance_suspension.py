"""Issue #12 Step 3: suspension after overdraft, login, and checkout blocks."""
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ANJS_CATALOG", "sample")

from gui import auth
from gui.data import SAMPLE_BOOKS
from gui.session import Session
from gui.store import Store


class CustomerSuspensionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = Store(Path(self.folder.name) / "store.json")
        self.email = "overdraft@example.com"
        self.password = "testpassword123"
        self.user = auth.register(self.store, "Test Customer", self.email, self.password)
        self.session = Session(self.store)
        self.session.sign_in(self.user)
        self.book = SAMPLE_BOOKS[0]

    def test_overdraft_order_is_saved_but_customer_is_signed_out(self):
        self.session.add_to_cart(self.book)
        order = self.session.checkout()
        self.assertIsNotNone(order)
        self.assertEqual(len(self.store.orders_for(self.email)), 1)
        record = self.store.get_user(self.email)
        self.assertTrue(record["suspended"])
        self.assertAlmostEqual(record["balance"], -round(self.book.price, 2) - 1.0)
        self.assertFalse(self.session.signed_in)
        self.assertEqual(self.session.cart, [])

    def test_already_suspended_session_cannot_checkout(self):
        self.store.update_user(self.email, lambda r: r.__setitem__("suspended", True))
        self.session.add_to_cart(self.book)
        self.assertIsNone(self.session.checkout())
        self.assertFalse(self.session.signed_in)
        self.assertEqual(self.store.orders_for(self.email), [])

    def test_store_rejects_direct_order_from_suspended_account(self):
        self.store.update_user(self.email, lambda r: r.__setitem__("suspended", True))
        with self.assertRaisesRegex(ValueError, "suspended"):
            self.store.add_order(self.email, [self.book.id])
        self.assertEqual(self.store.orders_for(self.email), [])

    def test_password_login_rejects_suspended_account(self):
        self.store.update_user(self.email, lambda r: r.__setitem__("suspended", True))
        with self.assertRaisesRegex(auth.AuthError, "suspended"):
            auth.authenticate_password(self.store, self.email, self.password)

    def test_face_login_rejects_suspended_account(self):
        features = [1.0] + [0.0] * 127
        self.store.add_face_template(self.email, features)
        self.store.update_user(self.email, lambda r: r.__setitem__("suspended", True))
        with self.assertRaisesRegex(auth.AuthError, "suspended"):
            auth.authenticate_face(self.store, features)

    def test_funded_checkout_keeps_session_active(self):
        self.store.update_user(self.email, lambda r: r.__setitem__("balance", 100.0))
        self.session.add_to_cart(self.book)
        self.assertIsNotNone(self.session.checkout())
        self.assertTrue(self.session.signed_in)
        self.assertFalse(self.store.get_user(self.email).get("suspended", False))

    def test_guest_checkout_still_works(self):
        guest = Session(self.store)
        guest.add_to_cart(self.book)
        self.assertIsNotNone(guest.checkout(contact_email="guest@example.com"))
        self.assertEqual(len(self.store._data["guest_orders"]), 1)


if __name__ == "__main__":
    unittest.main()
