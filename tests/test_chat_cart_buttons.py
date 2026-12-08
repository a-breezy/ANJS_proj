"""The Ask chat never changes the cart; "Add to cart" buttons under a reply do."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ANJS_CATALOG", "sample")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from gui import auth, data, llm, rag  # noqa: E402
from gui.data import User  # noqa: E402
from gui.pages.chat import Bubble, ChatPage  # noqa: E402
from gui.session import Session  # noqa: E402
from gui.store import Store  # noqa: E402

app = QApplication.instance() or QApplication([])
SU = User("Sam Super", "sam@example.com", "SU")
RC = User("Rita Reader", "rita@example.com", "RC")


def wait_until(condition, seconds=5):
    end = time.time() + seconds
    while time.time() < end and not condition():
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()
    assert condition(), "timed out"


def fake(*pieces):
    calls = []

    def stream(messages, **kwargs):
        calls.append(messages)
        yield from pieces

    stream.calls = calls
    return stream


class CartButtonTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "store.json")
        for user in (SU, RC):
            auth.register(self.store, user.name, user.email, "password123")
            self.store.set_role(user.email, user.role)
        self.session = Session(self.store)
        rag.reset_index()
        self.addCleanup(rag.reset_index)
        self.book = data.BOOKS[0]
        self.other = data.BOOKS[1]

    def chat_as(self, user=None):
        if user is not None:
            self.session.sign_in(user)
        return ChatPage(self.session)

    def ask(self, chat, text, model):
        with mock.patch.object(llm, "stream_chat", model):
            chat.send(text)
            wait_until(lambda: not chat.busy)
        return chat.messages.itemAt(chat.messages.count() - 1).widget()

    @staticmethod
    def add_buttons(bubble):
        return [b for b in bubble.findChildren(QPushButton) if b.text().startswith(("Add to cart", "In cart"))]

    def test_question_suggestion_shows_button_and_leaves_cart_alone(self):
        chat = self.chat_as(RC)
        bubble = self.ask(chat, "Recommend a mystery", fake(f"Try this one. [[suggest: {self.book.id}]]"))
        self.assertEqual(self.session.cart, [])
        buttons = self.add_buttons(bubble)
        self.assertEqual(len(buttons), 1)
        self.assertIn(self.book.title[:20], buttons[0].text())
        self.assertIn(self.book.price_text, buttons[0].text())

    def test_click_adds_with_session_api_and_marks_in_cart(self):
        chat = self.chat_as(RC)
        bubble = self.ask(chat, "Recommend a mystery", fake(f"Try this. [[suggest: {self.book.id}]]"))
        button = self.add_buttons(bubble)[0]
        button.click()
        self.assertEqual(self.session.cart, [self.book])
        self.assertEqual((button.text().startswith("In cart ✓"), button.isEnabled()), (True, False))
        button.click()  # disabled, but even a stray click must not duplicate
        self.assertEqual(len(self.session.cart), 1)

    def test_button_follows_cart_removal(self):
        chat = self.chat_as(RC)
        bubble = self.ask(chat, "Recommend", fake(f"[[suggest: {self.book.id}]]"))
        button = self.add_buttons(bubble)[0]
        button.click()
        self.session.remove_from_cart(0)
        self.assertTrue(button.isEnabled())
        self.assertTrue(button.text().startswith("Add to cart"))

    def test_guest_can_add_with_the_button(self):
        chat = self.chat_as(None)
        bubble = self.ask(chat, "Recommend", fake(f"Read this. [[suggest: {self.book.id}]]"))
        self.add_buttons(bubble)[0].click()
        self.assertEqual(self.session.cart, [self.book])

    def test_vip_price_rules_come_from_the_session(self):
        chat = self.chat_as(User("Vi", "vi@example.com", "VC"))
        bubble = self.ask(chat, "Recommend", fake(f"[[suggest: {self.book.id}]]"))
        self.add_buttons(bubble)[0].click()
        self.assertEqual(self.session.cart_total, round(self.book.price * (1 - self.session.user.discount), 2))

    def test_invalid_and_unknown_ids_are_ignored_and_capped(self):
        chat = self.chat_as(RC)
        ids = " ".join(f"[[suggest: {b.id}]]" for b in data.BOOKS[:6])
        bubble = self.ask(chat, "Recommend", fake(f"Many. [[suggest: 999999]] [[suggest: nope]] {ids}"))
        self.assertEqual(len(self.add_buttons(bubble)), 3)
        bubble = self.ask(chat, "Again", fake("Nothing. [[suggest: 999999]]"))
        self.assertEqual(self.add_buttons(bubble), [])
        self.assertEqual(self.session.cart, [])

    def test_marker_never_visible_in_text_or_history(self):
        chat = self.chat_as(RC)
        bubble = self.ask(chat, "Recommend", fake("Good pick ", "[[sugg", f"est: {self.book.id}]]"))
        self.assertNotIn("[[", bubble.label.text())
        self.assertTrue(all("[[" not in m["content"] for m in chat._history))
        self.assertEqual(bubble.label.text(), "Good pick")

    def test_title_fallback_when_model_forgets_marker(self):
        chat = self.chat_as(RC)
        bubble = self.ask(chat, "Who wrote it?", fake(f"You would like “{self.book.title}”."))
        self.assertEqual(len(self.add_buttons(bubble)), 1)
        self.assertEqual(self.session.cart, [])

    def test_explicit_request_shows_book_and_waits_for_click(self):
        chat = self.chat_as(RC)
        model = fake("unused")
        bubble = self.ask(chat, f"add {self.book.title} to my cart", model)
        self.assertEqual(model.calls, [])
        self.assertEqual(self.session.cart, [])
        self.assertIn("Add to cart", bubble.label.text())
        self.add_buttons(bubble)[0].click()
        self.assertEqual(self.session.cart, [self.book])

    def test_question_about_the_assistant_adds_nothing(self):
        chat = self.chat_as(RC)
        bubble = self.ask(chat, "Can the assistant add a book to my cart?", fake("It can suggest books."))
        self.assertEqual(self.session.cart, [])
        self.assertEqual(self.add_buttons(bubble), [])

    def test_su_gets_no_buttons_and_no_cart(self):
        chat = self.chat_as(SU)
        bubble = self.ask(chat, "Recommend a book", fake(f"Try this. [[suggest: {self.book.id}]]"))
        self.assertEqual(self.add_buttons(bubble), [])
        bubble = self.ask(chat, f"add {self.book.title} to my cart", fake("unused"))
        self.assertEqual(self.add_buttons(bubble), [])
        self.assertEqual(self.session.cart, [])

    def test_su_add_book_draft_still_works(self):
        chat = self.chat_as(SU)
        drafts = []
        chat.book_draft_ready.connect(drafts.append)
        marker = ('[[add_book: {"title": "Zzyzx Tales", "author": "Frank Herbert", "price": 12.99, '
                  '"category": "Science Fiction", "description": "A desert planet epic.", "year": 1965}]]')
        self.ask(chat, "add the book Zzyzx Tales by Frank Herbert, $12.99, Science Fiction", fake(f"Here. {marker}"))
        self.assertEqual(len(drafts), 1)

    def test_rag_answers_have_no_buttons(self):
        chat = self.chat_as(RC)
        bubble = self.ask(chat, "How do I become a VIP?", fake(f"Buy more. [[suggest: {self.book.id}]]"))
        self.assertEqual(self.add_buttons(bubble), [])
        self.assertNotIn("[[", bubble.label.text())

    def test_model_cart_claim_is_removed_and_cart_unchanged(self):
        chat = self.chat_as(RC)
        bubble = self.ask(chat, "Recommend", fake(f"Great pick! I've added it to your cart. [[suggest: {self.book.id}]]"))
        self.assertEqual(self.session.cart, [])
        self.assertNotIn("added it", bubble.label.text())
        self.assertIn("Add to cart", bubble.label.text())
        self.assertEqual(len(self.add_buttons(bubble)), 1)

    def test_prompt_forbids_claiming_an_add(self):
        prompt = llm.system_prompt(data.BOOKS, [], role="RC")
        self.assertIn("[[suggest:", prompt)
        self.assertIn("never say", prompt.lower())
        self.assertIn("Add to cart button", prompt)
        self.assertNotIn("[[add_to_cart", prompt)
        self.assertNotIn("[[suggest", llm.system_prompt(data.BOOKS, [], role="SU"))


if __name__ == "__main__":
    unittest.main()
