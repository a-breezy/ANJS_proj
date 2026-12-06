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
        self.assertEqual(tabs.count(), 3)
        self.assertEqual(
            [tabs.tabText(i) for i in range(3)],
            ["Order Lists", "Taboo Words", "Suspended Users"],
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


if __name__ == "__main__":
    unittest.main()
