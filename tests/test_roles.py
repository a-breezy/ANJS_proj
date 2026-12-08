"""Automated tests for bookstore user roles and permissions."""

import unittest

from gui.data import User


class TestRoles(unittest.TestCase):

    def setUp(self):
        self.visitor = User(
            name="Visitor",
            email="visitor@example.com",
            role="VS",
        )

        self.registered = User(
            name="Registered Customer",
            email="registered@example.com",
            role="RC",
        )

        self.vip = User(
            name="VIP Customer",
            email="vip@example.com",
            role="VC",
        )

        self.admin = User(
            name="Super User",
            email="admin@example.com",
            role="SU",
        )

    def test_default_role_is_registered_customer(self):
        user = User(
            name="New Customer",
            email="new@example.com",
        )
        self.assertEqual(user.role, "RC")

    def test_visitor_role(self):
        self.assertTrue(self.visitor.is_visitor)

    def test_registered_is_not_visitor(self):
        self.assertFalse(self.registered.is_visitor)

    def test_vip_is_not_visitor(self):
        self.assertFalse(self.vip.is_visitor)

    def test_admin_is_not_visitor(self):
        self.assertFalse(self.admin.is_visitor)

    def test_super_user_is_admin(self):
        self.assertTrue(self.admin.is_admin)

    def test_visitor_is_not_admin(self):
        self.assertFalse(self.visitor.is_admin)

    def test_registered_is_not_admin(self):
        self.assertFalse(self.registered.is_admin)

    def test_vip_is_not_admin(self):
        self.assertFalse(self.vip.is_admin)

    def test_vip_customer_has_vip_status(self):
        self.assertTrue(self.vip.is_vip)

    def test_registered_has_no_vip_status(self):
        self.assertFalse(self.registered.is_vip)

    def test_visitor_has_no_vip_status(self):
        self.assertFalse(self.visitor.is_vip)

    def test_admin_has_no_vip_status(self):
        self.assertFalse(self.admin.is_vip)

    def test_vip_discount(self):
        self.assertEqual(self.vip.discount, 0.10)

    def test_registered_no_discount(self):
        self.assertEqual(self.registered.discount, 0.0)

    def test_visitor_no_discount(self):
        self.assertEqual(self.visitor.discount, 0.0)

    def test_admin_no_discount(self):
        self.assertEqual(self.admin.discount, 0.0)

    def test_admin_can_manage_books(self):
        self.assertTrue(self.admin.can_manage_books)

    def test_visitor_cannot_manage_books(self):
        self.assertFalse(self.visitor.can_manage_books)

    def test_registered_cannot_manage_books(self):
        self.assertFalse(self.registered.can_manage_books)

    def test_vip_cannot_manage_books(self):
        self.assertFalse(self.vip.can_manage_books)

    def test_registered_can_view_history(self):
        self.assertTrue(self.registered.can_view_history)

    def test_vip_can_view_history(self):
        self.assertTrue(self.vip.can_view_history)

    def test_admin_can_view_history(self):
        self.assertTrue(self.admin.can_view_history)

    def test_visitor_cannot_view_history(self):
        self.assertFalse(self.visitor.can_view_history)

    def test_registered_can_use_ai(self):
        self.assertTrue(self.registered.can_use_ai)

    def test_vip_can_use_ai(self):
        self.assertTrue(self.vip.can_use_ai)

    def test_admin_can_use_ai(self):
        self.assertTrue(self.admin.can_use_ai)

    def test_invalid_role_has_no_admin_permissions(self):
        user = User(
            name="Invalid User",
            email="invalid@example.com",
            role="INVALID",
        )
        self.assertFalse(user.is_admin)
        self.assertFalse(user.can_manage_books)

    def test_invalid_role_has_no_customer_benefits(self):
        user = User(
            name="Invalid User",
            email="invalid@example.com",
            role="INVALID",
        )
        self.assertFalse(user.is_vip)
        self.assertFalse(user.can_view_history)
        self.assertFalse(user.can_use_ai)
        self.assertEqual(user.discount, 0.0)




class TestRolePropagation(unittest.TestCase):

    def setUp(self):
        import tempfile
        from pathlib import Path
        from gui.store import Store
        from gui.session import Session
        from gui.reviews import ReviewService
        from gui.data import BOOKS

        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.store = Store(
            Path(self.temp_dir.name) / "store.json"
        )
        self.session = Session(self.store)
        self.reviews = ReviewService(self.store)
        self.email = "customer@example.com"

        self.store.add_user({
            "name": "Test Customer",
            "email": self.email,
        })

        self.book = min(BOOKS, key=lambda b: b.price)
        self.store.update_user(self.email, lambda r: r.__setitem__("balance", 10000.0))  # fixture funds
        self.session.sign_in(
            User("Test Customer", self.email, "RC")
        )

    def test_checkout_updates_role_to_vip(self):
        for _ in range(4):
            self.session.add_to_cart(self.book)
            self.session.checkout()
        self.assertEqual(self.session.user.role, "VC")
        self.assertEqual(self.session.user.discount, 0.10)

    def test_role_change_propagates_from_store(self):
        self.store.set_role(self.email, "VC")
        self.session.sync_user_from_store()
        self.assertEqual(self.session.user.role, "VC")

    def test_vip_demotion_propagates_to_session(self):
        self.store.set_role(self.email, "VC")
        self.session.sync_user_from_store()
        # Spec: a comment with MORE than 3 taboo words is blocked, and the
        # 3rd warning (more than 2) suspends an RC / demotes a VC.
        for _ in range(3):
            self.reviews.submit_review(
                self.book.id, "Test Customer",
                self.email, 5, "spam scam trash idiot"
            )
        self.session.sync_user_from_store()
        self.assertEqual(self.session.user.role, "RC")
        self.assertEqual(self.session.user.discount, 0.0)

    def test_suspension_signs_user_out(self):
        # Spec: a comment with MORE than 3 taboo words is blocked, and the
        # 3rd warning (more than 2) suspends an RC / demotes a VC.
        for _ in range(3):
            self.reviews.submit_review(
                self.book.id, "Test Customer",
                self.email, 5, "spam scam trash idiot"
            )
        self.session.sync_user_from_store()
        self.assertFalse(self.session.signed_in)
        self.assertIsNone(self.session.user)

    def test_suspension_clears_cart(self):
        self.session.add_to_cart(self.book)
        self.store.update_user(self.email, lambda record: record.__setitem__("suspended", True))
        self.session.sync_user_from_store()
        self.assertEqual(self.session.cart, [])
        self.assertFalse(self.session.signed_in)

    def test_unchanged_role_remains_registered(self):
        self.session.sync_user_from_store()
        self.assertEqual(self.session.user.role, "RC")
        self.assertTrue(self.session.signed_in)

    def test_sync_without_signed_in_user(self):
        self.session.sign_out()
        self.session.sync_user_from_store()
        self.assertIsNone(self.session.user)

    def test_role_change_emits_signal(self):
        changes = []
        self.session.user_changed.connect(
            lambda: changes.append(True)
        )
        self.store.set_role(self.email, "VC")
        self.session.sync_user_from_store()
        self.assertEqual(len(changes), 1)


if __name__ == "__main__":
    unittest.main()
