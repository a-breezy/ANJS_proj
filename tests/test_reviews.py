"""Automated tests for reviews, ratings, moderation and suspension."""

import tempfile
import unittest
from pathlib import Path

from gui.data import BOOKS
from gui.store import Store
from gui.reviews import ReviewService, DEFAULT_TABOO_WORDS


BLOCKED = "spam scam trash idiot"  # spec: MORE than 3 taboo words blocks a comment


class TestReviews(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)

        self.path = Path(self.temp_dir.name) / "store.json"
        self.store = Store(self.path)
        self.reviews = ReviewService(self.store)

        self.email = "customer@example.com"
        self.store.add_user({
            "name": "Test Customer",
            "email": self.email,
        })

        self.book = BOOKS[0]
        self.book_id = self.book.id

    def submit(self, stars=5, comment="Great book"):
        return self.reviews.submit_review(
            self.book_id,
            "Test Customer",
            self.email,
            stars,
            comment,
        )

    # Review submission

    def test_clean_review_accepted(self):
        result = self.submit()
        self.assertTrue(result["accepted"])
        self.assertEqual(result["masked_count"], 0)

    def test_review_is_saved(self):
        self.submit()
        entries = self.reviews.reviews_for(self.book_id)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["comment"], "Great book")
        self.assertEqual(entries[0]["stars"], 5)

    def test_book_without_reviews(self):
        self.assertEqual(
            self.reviews.reviews_for(self.book_id), []
        )

    def test_empty_rating_summary(self):
        self.assertEqual(
            self.reviews.rating_summary(self.book_id),
            (0.0, 0),
        )

    def test_review_persistence(self):
        self.submit()
        reopened = ReviewService(Store(self.path))
        self.assertEqual(
            len(reopened.reviews_for(self.book_id)), 1
        )

    def test_visitor_can_submit_review(self):
        result = self.reviews.submit_review(
            self.book_id, "Visitor", None, 4, "Good book"
        )
        self.assertTrue(result["accepted"])

    # Purchase verification and weighted ratings

    def test_non_buyer_not_verified(self):
        self.assertFalse(
            self.reviews.has_purchased(
                self.email, self.book_id
            )
        )

    def test_buyer_is_verified(self):
        self.store.add_order(self.email, [self.book_id])
        self.assertTrue(
            self.reviews.has_purchased(
                self.email, self.book_id
            )
        )

    def test_guest_not_verified(self):
        self.store.add_order("guest", [self.book_id])
        self.assertFalse(
            self.reviews.has_purchased("guest", self.book_id)
        )

    def test_non_buyer_weight(self):
        self.submit()
        entry = self.reviews.reviews_for(self.book_id)[0]
        self.assertFalse(entry["verified_buyer"])
        self.assertEqual(entry["weight"], 1.0)

    def test_verified_buyer_weight(self):
        self.store.add_order(self.email, [self.book_id])
        self.submit()
        entry = self.reviews.reviews_for(self.book_id)[0]
        self.assertTrue(entry["verified_buyer"])
        self.assertEqual(entry["weight"], 2.0)

    def test_weighted_average_rating(self):
        self.reviews.submit_review(
            self.book_id, "Visitor", None, 2, "Average"
        )

        self.store.add_order(self.email, [self.book_id])
        self.submit(stars=5)

        average, count = self.reviews.rating_summary(
            self.book_id
        )

        self.assertEqual(average, 4.0)
        self.assertEqual(count, 2)

    def test_verified_buyer_sorted_first(self):
        self.reviews.submit_review(
            self.book_id, "Visitor", None, 3, "Good"
        )

        self.store.add_order(self.email, [self.book_id])
        self.submit()

        entries = self.reviews.reviews_for(self.book_id)
        self.assertTrue(entries[0]["verified_buyer"])
        self.assertFalse(entries[1]["verified_buyer"])

    # Taboo-word management

    def test_default_taboo_words(self):
        self.assertEqual(
            self.reviews.taboo_words(),
            DEFAULT_TABOO_WORDS,
        )

    def test_add_taboo_word(self):
        self.assertTrue(
            self.reviews.add_taboo_word(" offensive ")
        )
        self.assertIn(
            "offensive", self.reviews.taboo_words()
        )

    def test_duplicate_taboo_word_rejected(self):
        self.assertFalse(
            self.reviews.add_taboo_word("SPAM")
        )

    def test_empty_taboo_word_rejected(self):
        self.assertFalse(
            self.reviews.add_taboo_word("   ")
        )

    def test_remove_taboo_word(self):
        self.assertTrue(
            self.reviews.remove_taboo_word("spam")
        )
        self.assertNotIn(
            "spam", self.reviews.taboo_words()
        )

    def test_remove_unknown_taboo_word(self):
        self.assertFalse(
            self.reviews.remove_taboo_word("unknownword")
        )

    def test_case_insensitive_filter(self):
        text, count = self.reviews.filter_taboo("SPAM")
        self.assertEqual(text, "****")
        self.assertEqual(count, 1)

    def test_filter_preserves_clean_text(self):
        text, count = self.reviews.filter_taboo("Great book")
        self.assertEqual(text, "Great book")
        self.assertEqual(count, 0)

    def test_filter_matches_whole_words(self):
        text, count = self.reviews.filter_taboo("spamming")
        self.assertEqual(text, "spamming")
        self.assertEqual(count, 0)

    # Review moderation

    def test_one_taboo_word_masked(self):
        result = self.submit(comment="spam")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["masked_count"], 1)

        entry = self.reviews.reviews_for(self.book_id)[0]
        self.assertEqual(entry["comment"], "****")

    def test_two_taboo_words_masked(self):
        result = self.submit(comment="spam scam")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["masked_count"], 2)

        entry = self.reviews.reviews_for(self.book_id)[0]
        self.assertEqual(entry["comment"], "**** ****")

    def test_three_taboo_words_masked_four_blocked(self):
        # Spec: 1-3 taboo words are masked and the comment is posted.
        result = self.submit(comment="spam scam trash")
        self.assertTrue(result["accepted"])
        self.assertEqual(result["masked_count"], 3)

        # More than 3 blocks the comment; nothing new is posted.
        before = self.reviews.reviews_for(self.book_id)
        result = self.submit(comment=BLOCKED)
        self.assertFalse(result["accepted"])
        self.assertEqual(result["masked_count"], 4)
        self.assertEqual(self.reviews.reviews_for(self.book_id), before)


    def test_four_taboo_words_blocked(self):
        result = self.submit(
            comment="spam scam trash idiot"
        )
        self.assertFalse(result["accepted"])
        self.assertEqual(result["masked_count"], 4)

    # Warnings, suspension and VIP demotion

    def test_first_violation_issues_warning(self):
        result = self.submit(comment=BLOCKED)
        user = self.store.get_user(self.email)

        self.assertFalse(result["accepted"])
        self.assertEqual(user["warnings"], 1)
        self.assertFalse(user.get("suspended", False))


    def test_third_violation_suspends_registered_user(self):
        # Spec: an RC with MORE than 2 warnings (the 3rd) is suspended.
        self.submit(comment=BLOCKED)
        second = self.submit(comment=BLOCKED)
        self.assertFalse(second["suspended"])
        self.assertFalse(self.store.get_user(self.email).get("suspended", False))

        result = self.submit(comment=BLOCKED)

        user = self.store.get_user(self.email)
        self.assertTrue(result["suspended"])
        self.assertTrue(user["suspended"])
        self.assertEqual(user["warnings"], 3)


    def test_vip_demoted_after_more_than_two_warnings(self):
        self.store.set_role(self.email, "VC")

        self.submit(comment=BLOCKED)
        second = self.submit(comment=BLOCKED)
        self.assertFalse(second["demoted"])
        result = self.submit(comment=BLOCKED)

        user = self.store.get_user(self.email)
        self.assertTrue(result["demoted"])
        self.assertEqual(user["role"], "RC")
        self.assertEqual(user["warnings"], 0)
        self.assertFalse(user.get("suspended", False))


    def test_super_user_exempt_from_warning_penalty(self):
        self.store.set_role(self.email, "SU")

        result = self.submit(comment=BLOCKED)

        user = self.store.get_user(self.email)
        self.assertFalse(result["accepted"])
        self.assertEqual(user.get("warnings", 0), 0)
        self.assertFalse(user.get("suspended", False))
        self.assertEqual(user["role"], "SU")


    def test_suspended_user_list(self):
        for _ in range(3):
            self.submit(comment=BLOCKED)

        suspended = self.reviews.suspended_users()

        self.assertEqual(len(suspended), 1)
        self.assertEqual(suspended[0]["email"], self.email)


    def test_account_reactivation(self):
        # New moderation rules: block >3 taboo words and suspend on warning 3.
        for _ in range(3):
            self.submit(comment="spam scam trash idiot")
        self.assertTrue(self.store.get_user(self.email)["suspended"])
        self.store.add_user({"name": "Admin", "email": "admin@example.com", "role": "SU"})

        with self.assertRaises(ValueError):
            self.reviews.unsuspend_user(self.email)  # deposit required
        new_balance = self.reviews.deposit_and_reactivate(
            "admin@example.com", self.email, "10.00"
        )
        user = self.store.get_user(self.email)
        self.assertEqual(new_balance, 10.0)
        self.assertFalse(user["suspended"])
        self.assertEqual(user["warnings"], 0)
        self.assertEqual(self.reviews.suspended_users(), [])

    def test_suspension_persistence(self):
        for _ in range(3):
            self.submit(comment=BLOCKED)

        reopened = Store(self.path)
        user = reopened.get_user(self.email)

        self.assertTrue(user["suspended"])
        self.assertEqual(user["warnings"], 3)


class TestSUOrderLists(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.store = Store(
            Path(self.temp_dir.name) / "store.json"
        )
        self.service = ReviewService(self.store)
        self.book = BOOKS[0]

    def add_reviews(self, stars, count):
        for i in range(count):
            self.service.submit_review(
                self.book.id, f"Visitor {i}",
                None, stars, "Book review"
            )

    def in_to_order(self):
        return any(
            b.id == self.book.id
            for b, _, _ in self.service.to_order_books()
        )

    def in_no_order(self):
        return any(
            b.id == self.book.id
            for b, _, _ in self.service.no_order_books()
        )

    def test_high_rated_book_in_to_order_list(self):
        self.add_reviews(5, 4)
        self.assertTrue(self.in_to_order())

    def test_low_rated_book_in_no_order_list(self):
        self.add_reviews(1, 4)
        self.assertTrue(self.in_no_order())

    def test_three_high_ratings_not_enough(self):
        self.add_reviews(5, 3)
        self.assertFalse(self.in_to_order())

    def test_three_low_ratings_not_enough(self):
        self.add_reviews(1, 3)
        self.assertFalse(self.in_no_order())

    def test_exactly_four_stars_excluded(self):
        self.add_reviews(4, 4)
        self.assertFalse(self.in_to_order())

    def test_exactly_two_stars_excluded(self):
        self.add_reviews(2, 4)
        self.assertFalse(self.in_no_order())

    def test_average_rating_excluded_from_both(self):
        self.add_reviews(3, 4)
        self.assertFalse(self.in_to_order())
        self.assertFalse(self.in_no_order())

    def test_no_reviews_excluded_from_both(self):
        self.assertFalse(self.in_to_order())
        self.assertFalse(self.in_no_order())


if __name__ == "__main__":
    unittest.main()
