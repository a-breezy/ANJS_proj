"""Issue #12 SU deposits and account reactivation; uses temporary store, no webcam."""
import tempfile
import unittest
from pathlib import Path

from gui import auth
from gui.reviews import ReviewService
from gui.store import Store


class TestBalanceReactivation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "store.json"
        self.store = Store(self.path)
        self.admin_email = "su@example.com"
        self.customer_email = "customer@example.com"
        auth.register(self.store, "Super User", self.admin_email, "adminpass123")
        self.store.set_role(self.admin_email, "SU")  # SU role must persist in the store
        auth.register(self.store, "Customer", self.customer_email, "customerpass123")
        self.store.update_user(self.customer_email, lambda r: r.update(
            balance=-6.00, suspended=True, warnings=2
        ))
        self.reviews = ReviewService(self.store)

    @property
    def customer(self):
        # Always read the saved record, not a stale copy.
        return self.store.get_user(self.customer_email)

    def test_sufficient_deposit_reactivates(self):
        balance = self.reviews.deposit_and_reactivate(
            self.admin_email, self.customer_email, "10.00")
        self.assertEqual(balance, 4.00)
        self.assertEqual(self.customer["balance"], 4.00)
        self.assertFalse(self.customer["suspended"])
        self.assertEqual(self.customer["warnings"], 0)
        self.assertEqual(Store(self.path).get_user(self.customer_email)["balance"], 4.0)

    def test_exactly_zero_is_rejected_without_mutation(self):
        with self.assertRaisesRegex(ValueError, "above.*0.00"):
            self.reviews.deposit_and_reactivate(self.admin_email, self.customer_email, 6.0)
        self.assertEqual(self.customer["balance"], -6.0)
        self.assertTrue(self.customer["suspended"])
        self.assertEqual(self.customer["warnings"], 2)
        self.assertEqual(Store(self.path).get_user(self.customer_email)["balance"], -6.0)

    def test_still_negative_is_rejected(self):
        with self.assertRaises(ValueError):
            self.reviews.deposit_and_reactivate(self.admin_email, self.customer_email, 3.0)
        self.assertEqual(self.customer["balance"], -6.0)
        self.assertTrue(self.customer["suspended"])

    def test_non_su_cannot_deposit(self):
        with self.assertRaises(PermissionError):
            self.reviews.deposit_and_reactivate(self.customer_email, self.customer_email, 10.0)
        self.assertTrue(self.customer["suspended"])

    def test_suspended_su_cannot_deposit(self):
        self.store.update_user(self.admin_email, lambda r: r.__setitem__("suspended", True))
        with self.assertRaises(PermissionError):
            self.reviews.deposit_and_reactivate(self.admin_email, self.customer_email, 10.0)

    def test_invalid_amounts_rejected(self):
        for amount in ("", "abc", "NaN", "Infinity", "0", "-1", "1.234", True):
            with self.subTest(amount=amount), self.assertRaises(ValueError):
                self.reviews.deposit_and_reactivate(
                    self.admin_email, self.customer_email, amount)
        self.assertEqual(self.customer["balance"], -6.0)
        self.assertTrue(self.customer["suspended"])

    def test_old_reactivation_bypass_is_disabled(self):
        with self.assertRaises(ValueError):
            self.reviews.unsuspend_user(self.customer_email)
        self.assertTrue(self.customer["suspended"])

    def test_cannot_deposit_into_active_or_missing_account(self):
        with self.assertRaises(ValueError):
            self.reviews.deposit_and_reactivate(self.admin_email, "missing@example.com", 10.0)
        self.store.update_user(self.customer_email, lambda r: r.__setitem__("suspended", False))
        with self.assertRaises(ValueError):
            self.reviews.deposit_and_reactivate(self.admin_email, self.customer_email, 10.0)

    def test_password_login_blocked_before_deposit_then_allowed(self):
        with self.assertRaisesRegex(auth.AuthError, "suspended"):
            auth.authenticate_password(self.store, self.customer_email, "customerpass123")
        self.reviews.deposit_and_reactivate(self.admin_email, self.customer_email, 10.0)
        user = auth.authenticate_password(self.store, self.customer_email, "customerpass123")
        self.assertEqual(user.email, self.customer_email)

    def test_face_login_blocked_before_deposit_then_allowed(self):
        template = [1.0] + [0.0] * 127
        self.store.add_face_template(self.customer_email, template)
        with self.assertRaisesRegex(auth.AuthError, "suspended"):
            auth.authenticate_face(self.store, template)
        self.reviews.deposit_and_reactivate(self.admin_email, self.customer_email, 10.0)
        user = auth.authenticate_face(self.store, template)
        self.assertEqual(user.email, self.customer_email)


if __name__ == "__main__":
    unittest.main()
