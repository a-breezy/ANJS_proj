"""Book review submission GUI tests for Issue #16."""

import os
import tempfile
import unittest
from unittest import mock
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



class TestRegisteredBuyerReviews(unittest.TestCase):

    setUpClass = classmethod(
        TestBookReviewSubmission.setUpClass.__func__
    )
    submit = TestBookReviewSubmission.submit

    def setUp(self):
        TestBookReviewSubmission.setUp(self)
        from gui.data import User

        self.email = "buyer@example.com"
        self.store.add_user({
            "name": "Test Buyer",
            "email": self.email,
            "role": "RC",
        })
        self.session.sign_in(
            User("Test Buyer", self.email, "RC")
        )

    def open_dialog(self, purchased=False):
        if purchased:
            self.store.add_order(self.email, [self.book.id])

        self.dialog.close()
        self.dialog = BookReviewsDialog(self.book, self.session)
        self.addCleanup(self.dialog.close)

    def labels(self):
        from PySide6.QtWidgets import QLabel
        return [x.text() for x in self.dialog.findChildren(QLabel)]

    def test_verified_buyer_badge_displayed(self):
        self.open_dialog(purchased=True)
        self.assertIn(
            "✓ Verified Buyer (2x weight)", self.labels()
        )

    def test_non_buyer_badge_not_displayed(self):
        self.open_dialog()
        self.assertNotIn(
            "✓ Verified Buyer (2x weight)", self.labels()
        )

    def test_registered_review_author(self):
        self.open_dialog()
        self.submit("Enjoyable book")
        reviews = self.dialog.service.reviews_for(self.book.id)
        self.assertEqual(reviews[0]["author_name"], "Test Buyer")
        self.assertEqual(reviews[0]["author_email"], self.email)

    def test_purchased_book_review_verified(self):
        self.open_dialog(purchased=True)
        self.submit("Excellent book")
        reviews = self.dialog.service.reviews_for(self.book.id)
        self.assertTrue(reviews[0]["verified_buyer"])

    def test_unpurchased_book_review_not_verified(self):
        self.open_dialog()
        self.submit("Interesting book")
        reviews = self.dialog.service.reviews_for(self.book.id)
        self.assertFalse(reviews[0]["verified_buyer"])



    def test_updated_review_replaces_previous_review(self):
        self.open_dialog()
        self.submit("Original review")
        self.submit("Updated review", 2)

        reviews = self.dialog.service.reviews_for(self.book.id)
        self.assertEqual(len(reviews), 1)
        self.assertEqual(reviews[0]["comment"], "Updated review")
        self.assertEqual(reviews[0]["stars"], 3)

    def test_replacement_updates_rating_display(self):
        self.open_dialog()
        self.submit("Excellent book")
        self.submit("Changed my opinion", 4)

        summary = self.dialog.summary_label.text()
        self.assertIn("1.00", summary)
        self.assertIn("(1 review;", summary)

    def test_verified_buyer_weighted_rating_display(self):
        self.open_dialog(purchased=True)
        self.dialog.service.submit_review(
            book_id=self.book.id,
            author_name="Visitor",
            author_email=None,
            stars=2,
            comment="Average experience",
        )
        self.submit("Excellent book")

        summary = self.dialog.summary_label.text()
        self.assertIn("4.00", summary)
        self.assertIn("(2 reviews;", summary)



    def test_registered_customer_suspended_after_three_violations(self):
        self.open_dialog()
        self.dialog.service.add_taboo_word("testforbidden")

        with mock.patch("gui.review_dialog.QMessageBox.warning"):
            for _ in range(3):
                self.dialog.comment_box.setPlainText(
                    "testforbidden " * 4
                )
                self.dialog._on_submit()

        self.assertTrue(
            self.store.get_user(self.email)["suspended"]
        )
        self.assertIsNone(self.session.user)

    def test_vip_demotion_updates_session(self):
        self.store.set_role(self.email, "VC")
        self.session.sync_user_from_store()
        self.open_dialog()
        self.dialog.service.add_taboo_word("testforbidden")

        self.assertEqual(self.session.user.role, "VC")

        with mock.patch("gui.review_dialog.QMessageBox.warning"):
            for _ in range(3):
                self.dialog.comment_box.setPlainText(
                    "testforbidden " * 4
                )
                self.dialog._on_submit()

        self.assertEqual(
            self.store.get_user(self.email)["role"], "RC"
        )
        self.assertEqual(self.session.user.role, "RC")


if __name__ == "__main__":
    unittest.main()
