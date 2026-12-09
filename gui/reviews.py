"""Book reviews, weighted star ratings, taboo-word moderation, and SU order lists."""
from __future__ import annotations

import re
from datetime import date

from .data import Book, book_by_id
from .store import Store

DEFAULT_TABOO_WORDS = ["spam", "scam", "trash", "idiot"]


class ReviewService:
    """Encapsulates all review, rating, taboo moderation, and order-list rules."""

    def __init__(self, store: Store) -> None:
        self.store = store
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        if self.store.get_taboo_words() is None:
            self.store.set_taboo_words(DEFAULT_TABOO_WORDS)

    # --- Purchase Verification --------------------------------------------
    def has_purchased(self, email: str | None, book_id: int) -> bool:
        """Return True if the signed-in user has ordered this book."""
        # Harmless guard: guest checkout no longer exists (see Session.checkout).
        if not email or email.strip().lower() == "guest":
            return False
        for order in self.store.orders_for(email):
            if book_id in order.get("book_ids", []):
                return True
        return False

    # --- Taboo Words (SU-maintained) --------------------------------------
    def taboo_words(self) -> list[str]:
        return self.store.get_taboo_words() or []

    def add_taboo_word(self, word: str) -> bool:
        cleaned = word.strip().lower()
        words = self.taboo_words()
        if not cleaned or cleaned in words:
            return False
        self.store.set_taboo_words([*words, cleaned])
        return True

    def remove_taboo_word(self, word: str) -> bool:
        cleaned = word.strip().lower()
        words = self.taboo_words()
        if cleaned not in words:
            return False
        words.remove(cleaned)
        self.store.set_taboo_words(words)
        return True

    def filter_taboo(self, text: str) -> tuple[str, int]:
        """Replace taboo words with '*' and return (censored_text, taboo_count)."""
        words = self.taboo_words()
        if not words:
            return text, 0

        sorted_words = sorted(words, key=len, reverse=True)
        pattern = re.compile(
            r"\b(" + "|".join(re.escape(w) for w in sorted_words) + r")\b",
            flags=re.IGNORECASE,
        )
        count = 0

        def _replace(match: re.Match) -> str:
            nonlocal count
            count += 1
            return "*" * len(match.group(0))

        return pattern.sub(_replace, text), count

    # --- Reviews & Weighted Ratings ---------------------------------------
    def reviews_for(self, book_id: int) -> list[dict]:
        """Return reviews for a book with verified buyers sorted to the top."""
        raw = self.store.get_reviews(book_id)
        return sorted(raw, key=lambda r: (not r.get("verified_buyer", False)))

    def rating_summary(self, book_id: int) -> tuple[float, int]:
        """Return (weighted_average_stars, review_count).

        Verified buyers receive weight 2.0; non-buyers receive weight 1.0.
        """
        reviews = self.store.get_reviews(book_id)
        if not reviews:
            return 0.0, 0

        weighted_sum = 0.0
        total_weight = 0.0
        for r in reviews:
            weight = 2.0 if r.get("verified_buyer", False) else 1.0
            weighted_sum += float(r["stars"]) * weight
            total_weight += weight

        return round(weighted_sum / total_weight, 2), len(reviews)

    def submit_review(
        self,
        book_id: int,
        author_name: str,
        author_email: str | None,
        stars: int,
        comment: str,
    ) -> dict:
        """Post a review, mask 1-3 taboo words, or block more than 3 and penalize user."""
        stars = max(1, min(5, int(stars)))
        cleaned_comment, taboo_count = self.filter_taboo(comment.strip())

        if taboo_count > 3:
            demoted = False
            suspended = False
            msg = f"Comment blocked: contained {taboo_count} taboo words (more than 3 is not allowed)."

            def penalize(user: dict) -> tuple[str, bool, bool]:
                if user.get("role") == "SU":
                    return "", False, False
                warnings = user.get("warnings", 0) + 1
                user["warnings"] = warnings
                extra, demoted, suspended = "", False, False
                # Spec: more than 2 warnings (i.e. the 3rd) suspends an RC.
                # Team choice for VCs: the spec says "a VC will be demoted to
                # an RC"; we demote on the same trigger (warnings > 2) and
                # reset warnings to 0. To demote on every warning instead,
                # change this to `warnings >= 1` for the VC branch.
                if warnings > 2:
                    if user.get("role") == "VC":
                        user["role"] = "RC"
                        user["warnings"] = 0
                        # Stop the next order from instantly re-promoting them.
                        user["promotion_baseline"] = {
                            "purchases": user.get("purchase_count", 0),
                            "spent": user.get("total_spent", 0.0),
                        }
                        demoted = True
                        extra = (
                            " You reached 3 warnings and were demoted from VIP (VC) "
                            "to Registered Customer (RC)."
                        )
                    else:
                        user["suspended"] = True
                        suspended = True
                        extra = " You reached 3 warnings and your account has been suspended."
                else:
                    extra = f" Warning issued ({warnings}/3)."
                return extra, demoted, suspended

            if author_email and self.store.get_user(author_email) is not None:
                extra, demoted, suspended = self.store.update_user(author_email, penalize)
                msg += extra

            return {
                "accepted": False,
                "masked_count": taboo_count,
                "message": msg,
                "demoted": demoted,
                "suspended": suspended,
            }

        # One review per signed-in author per book: add_review replaces their
        # earlier one. A blocked comment returned above, so it never replaces.
        # TODO(team): decide visitor limits (visitors have no email, so they
        # can still post several reviews on one book).
        verified = self.has_purchased(author_email, book_id)
        entry = {
            "author_name": author_name.strip() or "Visitor",
            "author_email": (author_email or "").strip().lower(),
            "stars": stars,
            "comment": cleaned_comment,
            "verified_buyer": verified,
            "weight": 2.0 if verified else 1.0,
            "placed": date.today().isoformat(),
        }
        self.store.add_review(book_id, entry)

        msg = "Review posted!"
        if taboo_count > 0:
            msg = f"Review posted ({taboo_count} taboo word(s) masked with '*')."

        return {
            "accepted": True,
            "masked_count": taboo_count,
            "message": msg,
            "demoted": False,
            "suspended": False,
        }

    # --- SU Order Lists & Account Reactivation ----------------------------
    def _rated_books(self) -> list[tuple[Book, float, int]]:
        """(book, weighted average, review count) for every reviewed catalog book."""
        rated = []
        for key in self.store.review_book_ids():
            book = book_by_id(key)
            if book is None:
                continue
            avg, count = self.rating_summary(book.id)
            rated.append((book, avg, count))
        return rated

    def no_order_books(self) -> list[tuple[Book, float, int]]:
        """Books with > 3 reviews and weighted average rating < 2.0 (SU only)."""
        return [(b, avg, n) for b, avg, n in self._rated_books() if n > 3 and avg < 2.0]

    def to_order_books(self) -> list[tuple[Book, float, int]]:
        """Books with > 3 reviews and weighted average rating > 4.0 (SU only)."""
        return [(b, avg, n) for b, avg, n in self._rated_books() if n > 3 and avg > 4.0]

    def suspended_users(self) -> list[dict]:
        return [
            u
            for u in self.store.list_users()
            if u.get("suspended", False)
        ]
    
    def unsuspend_user(self, email: str) -> None:
        """Prevent reactivation without an SU deposit."""
        raise ValueError(
            "Reactivation requires an SU deposit leaving a positive balance."
        )

    def deposit_and_reactivate(
        self, admin_email: str, email: str, amount: float | str
    ) -> float:
        """Use the store to validate and perform SU reactivation."""
        return self.store.reactivate_with_deposit(
            admin_email, email, amount
        )
