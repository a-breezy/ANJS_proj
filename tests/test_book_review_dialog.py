"""Book review submission GUI tests for Issue #16."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication
from gui.data import BOOKS
from gui.store import Store
from gui.session import Session
from gui.review_dialog import BookReviewsDialog


class TestBookReviewSubmission(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / "store.json")
        self.session = Session(self.store)
        self.book = BOOKS[0]
        self.dialog = BookReviewsDialog(self.book, self.session)
        self.addCleanup(self.dialog.close)

    def submit(self, comment, index=0):
        self.dialog.comment_box.setPlainText(comment)
        self.dialog.star_combo.setCurrentIndex(index)
        with patch("gui.review_dialog.QMessageBox.information"):
            self.dialog._on_submit()

    def test_initial_rating_summary(self):
        self.assertIn("No ratings yet", self.dialog.summary_label.text())

    def test_five_rating_options(self):
        self.assertEqual(self.dialog.star_combo.count(), 5)

    def test_visitor_review_saved(self):
        self.submit("Wonderful book")
        reviews = self.dialog.service.reviews_for(self.book.id)
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]["author_name"], "Visitor")
        self.assertEqual(reviews[0]["comment"], "Wonderful book")

    def test_selected_rating_saved(self):
        self.submit("Average book", index=2)
        reviews = self.dialog.service.reviews_for(self.book.id)
        self.assertEqual(reviews[0]["stars"], 3)

    def test_successful_submission_clears_comment(self):
        self.submit("Excellent book")
        self.assertEqual(self.dialog.comment_box.toPlainText(), "")

    def test_rating_summary_updates(self):
        self.submit("Excellent book")
        self.assertIn("5.00", self.dialog.summary_label.text())
        self.assertIn("1 review", self.dialog.summary_label.text())



    def test_empty_comment_rejected(self):
        from unittest.mock import patch

        self.dialog.comment_box.setPlainText("")
        with patch("gui.review_dialog.QMessageBox.warning") as warning:
            self.dialog._on_submit()
            warning.assert_called_once()

        self.assertEqual(
            self.dialog.service.rating_summary(self.book.id)[1], 0
        )

    def test_whitespace_comment_rejected(self):
        from unittest.mock import patch

        self.dialog.comment_box.setPlainText("   ")
        with patch("gui.review_dialog.QMessageBox.warning") as warning:
            self.dialog._on_submit()
            warning.assert_called_once()

        self.assertEqual(
            self.dialog.service.rating_summary(self.book.id)[1], 0
        )

    def test_taboo_word_filtered(self):
        self.dialog.service.add_taboo_word("testforbidden")
        self.submit("This book is testforbidden")
        reviews = self.dialog.service.reviews_for(self.book.id)
        self.assertEqual(len(reviews), 1)
        self.assertNotIn("testforbidden", reviews[0]["comment"])
        self.assertIn("*", reviews[0]["comment"])

    def test_four_taboo_words_blocked(self):
        from unittest.mock import patch

        self.dialog.service.add_taboo_word("testforbidden")
        self.dialog.comment_box.setPlainText(
            "testforbidden testforbidden testforbidden testforbidden"
        )

        with patch("gui.review_dialog.QMessageBox.warning") as warning:
            self.dialog._on_submit()
            warning.assert_called_once()

        self.assertEqual(
            self.dialog.service.rating_summary(self.book.id)[1], 0
        )


if __name__ == "__main__":
    unittest.main()
