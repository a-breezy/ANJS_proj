"""GUI tests for Super-User moderation (Issue #16)."""

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QTabWidget

from gui.data import BOOKS
from gui.store import Store
from gui.session import Session
from gui.review_dialog import SuperUserModerationDialog


class TestModerationOrderLists(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "store.json")
        self.session = Session(self.store)
        self.dialog = SuperUserModerationDialog(self.session)
        self.addCleanup(self.dialog.close)

    def add_reviews(self, book, stars, count):
        for i in range(count):
            self.dialog.service.submit_review(
                book_id=book.id,
                author_name=f"Visitor {i}",
                author_email=None,
                stars=stars,
                comment="Book review",
            )
        self.dialog._refresh_all()

    def list_text(self, widget):
        return [
            widget.item(i).text()
            for i in range(widget.count())
        ]

    def test_moderation_tabs(self):
        tabs = self.dialog.findChild(QTabWidget)
        self.assertEqual(tabs.count(), 4)
        self.assertEqual(
            [tabs.tabText(i) for i in range(4)],
            ["Order Lists", "Taboo Words", "Suspended Users", "Accounts"],
        )

    def test_empty_to_order_list(self):
        self.assertIn(
            "No books currently qualify",
            self.dialog.to_order_list.item(0).text(),
        )

    def test_empty_no_order_list(self):
        self.assertIn(
            "No books currently qualify",
            self.dialog.no_order_list.item(0).text(),
        )

    def test_high_rated_book_displayed(self):
        book = BOOKS[0]
        self.add_reviews(book, 5, 4)
        entries = self.list_text(self.dialog.to_order_list)
        self.assertTrue(any(book.title in x for x in entries))
        self.assertTrue(any("5.00" in x for x in entries))

    def test_low_rated_book_displayed(self):
        book = BOOKS[0]
        self.add_reviews(book, 1, 4)
        entries = self.list_text(self.dialog.no_order_list)
        self.assertTrue(any(book.title in x for x in entries))
        self.assertTrue(any("1.00" in x for x in entries))

    def test_insufficient_reviews_not_displayed(self):
        self.add_reviews(BOOKS[0], 5, 3)
        self.assertIn(
            "No books currently qualify",
            self.dialog.to_order_list.item(0).text(),
        )

    def test_boundary_rating_not_displayed(self):
        self.add_reviews(BOOKS[0], 4, 4)
        self.assertIn(
            "No books currently qualify",
            self.dialog.to_order_list.item(0).text(),
        )




class TestTabooWordManagement(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "store.json")
        self.session = Session(self.store)
        self.dialog = SuperUserModerationDialog(self.session)
        self.addCleanup(self.dialog.close)

    def words(self):
        widget = self.dialog.taboo_list
        return [widget.item(i).text() for i in range(widget.count())]

    def test_default_words_displayed(self):
        self.assertTrue(self.words())
        self.assertEqual(
            sorted(self.words()),
            sorted(self.dialog.service.taboo_words()),
        )

    def test_add_word_updates_list(self):
        self.dialog.word_input.setText("testforbidden")
        self.dialog._add_word()
        self.assertIn("testforbidden", self.words())
        self.assertIn(
            "testforbidden", self.dialog.service.taboo_words()
        )

    def test_successful_add_clears_input(self):
        self.dialog.word_input.setText("testforbidden")
        self.dialog._add_word()
        self.assertEqual(self.dialog.word_input.text(), "")

    def test_duplicate_word_not_added(self):
        before = self.words()
        self.dialog.word_input.setText(before[0])
        self.dialog._add_word()
        self.assertEqual(self.words(), before)

    def test_blank_word_not_added(self):
        before = self.words()
        self.dialog.word_input.setText("   ")
        self.dialog._add_word()
        self.assertEqual(self.words(), before)

    def test_remove_selected_word(self):
        self.dialog.word_input.setText("testforbidden")
        self.dialog._add_word()
        index = self.words().index("testforbidden")
        self.dialog.taboo_list.setCurrentRow(index)
        self.dialog._remove_word()
        self.assertNotIn("testforbidden", self.words())
        self.assertNotIn(
            "testforbidden", self.dialog.service.taboo_words()
        )

    def test_remove_without_selection(self):
        before = self.words()
        self.dialog.taboo_list.setCurrentRow(-1)
        self.dialog._remove_word()
        self.assertEqual(self.words(), before)




class TestSuspendedAccountManagement(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "store.json")
        self.session = Session(self.store)
        self.store.add_user({"name": "SU Admin", "email": "admin@example.com", "role": "SU"})
        from gui.data import User
        self.session.sign_in(User("SU Admin", "admin@example.com", "SU"))
        self.dialog = SuperUserModerationDialog(self.session)
        self.addCleanup(self.dialog.close)

    def suspend_customer(self, email="customer@example.com"):
        self.store.add_user({
            "name": "Test Customer",
            "email": email,
            "role": "RC",
            "suspended": True,
            "warnings": 3,
        })
        self.dialog._refresh_all()

    def entries(self):
        widget = self.dialog.susp_list
        return [widget.item(i).text().split(" — Balance:", 1)[0] for i in range(widget.count())]

    def reactivate(self):
        from unittest.mock import patch
        self.dialog.deposit_input.setText("10.00")
        # Avoid blocking modal message boxes during headless tests.
        with patch("gui.review_dialog.QMessageBox.warning"), patch("gui.review_dialog.QMessageBox.information"):
            self.dialog._deposit_selected()

    def test_empty_suspended_list(self):
        self.assertEqual(self.entries(), ["No suspended accounts."])

    def test_suspended_customer_displayed(self):
        self.suspend_customer()
        self.assertIn(
            "customer@example.com (Test Customer)",
            self.entries(),
        )

    def test_reactivate_selected_customer(self):
        self.suspend_customer()
        self.dialog.susp_list.setCurrentRow(0)
        self.reactivate()
        self.assertFalse(
            self.store.get_user("customer@example.com")["suspended"]
        )
        self.assertEqual(self.entries(), ["No suspended accounts."])

    def test_reactivate_without_selection(self):
        self.suspend_customer()
        before = self.entries()
        self.dialog.susp_list.setCurrentRow(-1)
        self.reactivate()
        self.assertEqual(self.entries(), before)

    def test_empty_placeholder_is_safe(self):
        self.dialog.susp_list.setCurrentRow(0)
        self.reactivate()
        self.assertEqual(self.entries(), ["No suspended accounts."])

    def test_only_selected_customer_reactivated(self):
        self.suspend_customer("first@example.com")
        self.suspend_customer("second@example.com")
        index = self.entries().index(
            "first@example.com (Test Customer)"
        )
        self.dialog.susp_list.setCurrentRow(index)
        self.reactivate()
        self.assertFalse(
            self.store.get_user("first@example.com")["suspended"]
        )
        self.assertTrue(
            self.store.get_user("second@example.com")["suspended"]
        )


if __name__ == "__main__":
    unittest.main()
