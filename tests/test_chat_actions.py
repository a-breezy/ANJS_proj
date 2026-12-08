"""Cart actions in the Ask chat: parsing, matching and applying (no Qt, no Ollama)."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

os.environ.setdefault("ANJS_CATALOG", "sample")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gui import chat_actions as ca  # noqa: E402
from gui import data  # noqa: E402
from gui.data import Book  # noqa: E402


def _book(i: int, title: str, author: str = "A. Writer") -> Book:
    return Book(i, title, author, 9.99, "Fiction", 0)


class FakeSession:
    def __init__(self) -> None:
        self.cart: list[Book] = []

    def add_to_cart(self, book: Book) -> None:
        self.cart.append(book)

    @property
    def cart_total(self) -> float:
        return round(sum(b.price for b in self.cart), 2)


class MarkerTests(unittest.TestCase):
    def test_markers_are_hidden_from_the_reply(self) -> None:
        raw = "Great pick! [[suggest: 4]]"
        self.assertEqual(ca.strip_markers(raw), "Great pick!")

    def test_half_written_marker_is_hidden_while_streaming(self) -> None:
        self.assertEqual(ca.strip_markers("Sure. [[add_to_c", streaming=True), "Sure.")
        self.assertEqual(ca.strip_markers("Sure. [[", streaming=True), "Sure.")
        self.assertEqual(ca.strip_markers("Sure. [[suggest: 4]] [[add_to_cart: 4]]", streaming=True), "Sure.")

    def test_normal_brackets_are_kept(self) -> None:
        self.assertEqual(ca.strip_markers("See [id 4] for details", streaming=True), "See [id 4] for details")

    def test_extract_ids_and_titles_without_duplicates(self) -> None:
        raw = "ok [[add_to_cart: 4]] [[ADD_TO_CART: “Small Systems”]] [[add_to_cart: 4]]"
        self.assertEqual(ca.extract_suggestions(raw), ["4", "Small Systems"])

    def test_buttons_are_capped(self) -> None:
        raw = " ".join(f"[[suggest: {b.id}]]" for b in data.BOOKS[:10])
        self.assertEqual(len(ca.suggested_books(raw, data.BOOKS)), ca.MAX_BUTTONS)

    def test_claim_detection(self) -> None:
        self.assertTrue(ca.claims_cart_change("Done! I've added it to your cart."))
        self.assertTrue(ca.claims_cart_change("I'll add Frankenstein to your cart now."))
        self.assertFalse(ca.claims_cart_change("You can open your cart from the Cart tab."))
        self.assertFalse(ca.claims_cart_change("Try The Quiet Orchard, $14.99."))


class FindBookTests(unittest.TestCase):
    BOOKS = [
        _book(1, "Frankenstein; Or, The Modern Prometheus", "Mary Shelley"),
        _book(2, "Pride and Prejudice", "Jane Austen"),
        _book(3, "The Great Gatsby", "F. Scott Fitzgerald"),
        _book(4, "The Great Escape", "P. Brickhill"),
    ]
    NO_SEARCH = staticmethod(lambda q: [])

    def find(self, query: str):
        return ca.find_books(query, self.BOOKS, self.NO_SEARCH)

    def test_exact_title_ignores_case_articles_and_punctuation(self) -> None:
        self.assertEqual([b.id for b in self.find("the great gatsby")], [3])
        self.assertEqual([b.id for b in self.find("Great Gatsby!")], [3])

    def test_main_title_matches_long_gutenberg_titles(self) -> None:
        self.assertEqual([b.id for b in self.find("Frankenstein")], [1])

    def test_title_with_and_inside(self) -> None:
        self.assertEqual([b.id for b in self.find("Pride and Prejudice")], [2])

    def test_ambiguous_returns_several(self) -> None:
        self.assertEqual({b.id for b in self.find("great")}, {3, 4})

    def test_unknown_title_finds_nothing(self) -> None:
        self.assertEqual(self.find("Quantum Gardening"), [])

    def test_filler_words_are_ignored(self) -> None:
        self.assertEqual([b.id for b in self.find("a copy of Frankenstein")], [1])
        self.assertEqual([b.id for b in self.find("the book called Pride and Prejudice")], [2])

    def test_search_fallback_only_returns_catalog_books(self) -> None:
        outsider = _book(99, "Not In Catalog")
        found = ca.find_books("zzz", self.BOOKS, lambda q: [self.BOOKS[1], outsider])
        self.assertEqual([b.id for b in found], [2])

    def test_marker_id_must_exist(self) -> None:
        self.assertEqual([b.id for b in ca.resolve_marker_arg("4")], [4])
        self.assertEqual(ca.resolve_marker_arg("999999"), [])


class ExplicitRequestTests(unittest.TestCase):
    def ask(self, message: str):
        return ca.explicit_add_request(message, FindBookTests.BOOKS)

    def test_simple_request(self) -> None:
        result = self.ask("Add Frankenstein to my cart")
        self.assertEqual([r.books[0].id for r in result], [1])

    def test_variants_of_wording(self) -> None:
        for text in (
            "please add the great gatsby to cart",
            "Put 'The Great Gatsby' in my shopping cart",
            "can you add The Great Gatsby into the basket?",
        ):
            result = self.ask(text)
            self.assertIsNotNone(result, text)
            self.assertEqual([b.id for b in result[0].books], [3], text)

    def test_two_titles(self) -> None:
        result = self.ask("add Frankenstein and Pride and Prejudice to my cart")
        self.assertEqual([r.books[0].id for r in result], [1, 2])

    def test_vague_requests_are_left_to_the_model(self) -> None:
        for text in ("add it to my cart", "add that one to my cart", "put them in my cart", "add the first one to my cart"):
            self.assertIsNone(self.ask(text), text)

    def test_not_a_cart_request(self) -> None:
        for text in ("What should I read next?", "Is my cart empty?", "I added a bookmark to my favourites"):
            self.assertIsNone(self.ask(text), text)

    def test_unknown_title_is_reported_not_added(self) -> None:
        result = self.ask("add Quantum Gardening to my cart")
        self.assertEqual(result[0].books, [])


class OfferTests(unittest.TestCase):
    """Explicit requests show a book and a button; the cart is never touched."""

    def test_found_book_is_offered_not_added(self) -> None:
        session = FakeSession()
        text, books = ca.offer_requests(session, ca.explicit_add_request("add Frankenstein to my cart", FindBookTests.BOOKS))
        self.assertEqual([b.id for b in books], [1])
        self.assertEqual(session.cart, [])
        self.assertIn("Add to cart", text)

    def test_not_found_offers_nothing(self) -> None:
        text, books = ca.offer_requests(FakeSession(), ca.explicit_add_request("add Quantum Gardening to my cart", FindBookTests.BOOKS))
        self.assertEqual(books, [])
        self.assertIn("couldn't find", text)

    def test_ambiguous_offers_each_candidate(self) -> None:
        text, books = ca.offer_requests(FakeSession(), ca.explicit_add_request("add great to my cart", FindBookTests.BOOKS))
        self.assertGreater(len(books), 1)
        self.assertIn("more than one book", text)

    def test_question_about_the_assistant_is_not_a_request(self) -> None:
        for q in ("Can the assistant add a book to my cart?", "Can you add a book to my cart?", "How does adding something to the cart work?"):
            self.assertIsNone(ca.explicit_add_request(q, FindBookTests.BOOKS), q)
        self.assertIsNotNone(ca.explicit_add_request("Can you add Frankenstein to my cart?", FindBookTests.BOOKS))

    def test_su_gets_a_refusal_and_no_books(self) -> None:
        class Su(FakeSession):
            can_shop = False
        text, books = ca.offer_requests(Su(), ca.explicit_add_request("add Frankenstein to my cart", FindBookTests.BOOKS))
        self.assertEqual((text, books), (ca.SU_REFUSAL, []))


class SuggestedBooksTests(unittest.TestCase):
    def test_marker_ids_are_validated(self) -> None:
        first = data.BOOKS[0]
        got = ca.suggested_books(f"Try it. [[suggest: {first.id}]] [[suggest: 999999]] [[suggest: Not A Real Book]]", data.BOOKS)
        self.assertEqual(got, [first])

    def test_legacy_marker_only_suggests(self) -> None:
        self.assertEqual(ca.suggested_books("x [[add_to_cart: 2]]", data.BOOKS), [data.book_by_id(2)])

    def test_exact_title_fallback(self) -> None:
        book = data.book_by_id(2)
        self.assertEqual(ca.suggested_books(f"You might enjoy “{book.title}” if you like that.", data.BOOKS), [book])

    def test_fallback_has_no_false_positives(self) -> None:
        books = FindBookTests.BOOKS
        self.assertEqual(ca.suggested_books("Frankensteins are scary and the great outdoors is nice.", books), [])
        self.assertEqual(ca.suggested_books("Nothing here.", books), [])

    def test_cart_claims_are_removed(self) -> None:
        text, removed = ca.remove_cart_claims("Great choice! I've added it to your cart. Enjoy!")
        self.assertTrue(removed)
        self.assertNotIn("cart", text)
        self.assertIn("Enjoy!", text)
        self.assertEqual(ca.remove_cart_claims("Open the Cart tab to check out."), ("Open the Cart tab to check out.", False))


if __name__ == "__main__":
    unittest.main()
