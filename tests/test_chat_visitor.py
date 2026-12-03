"""Visitors can use Ask (PR #20) but have no cart, so cart actions must not run for them."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ANJS_CATALOG", "sample")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui import data, llm  # noqa: E402
from gui.pages import chat as chat_module  # noqa: E402
from gui.session import Session  # noqa: E402
from gui.store import Store  # noqa: E402

app = QApplication.instance() or QApplication([])


class VisitorChatTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.session = Session(Store(Path(folder.name) / "store.json"))
        self.chat = chat_module.ChatPage(self.session)

    def test_explicit_add_asks_visitor_to_sign_in(self):
        self.chat.send(f"add {data.BOOKS[0].title} to my cart")
        self.assertEqual(self.session.cart, [])
        self.assertEqual(self.chat._history[-1]["content"], chat_module.SIGN_IN_TO_ADD)

    def test_model_marker_ignored_for_visitor(self):
        reply = self.chat._finish_reply(f"Try this one.\n[[add_to_cart: {data.BOOKS[0].id}]]")
        self.assertEqual(self.session.cart, [])
        self.assertIn(chat_module.SIGN_IN_TO_ADD, reply)
        self.assertNotIn("[[add_to_cart", reply)

    def test_visitor_prompt_has_no_cart_rules(self):
        self.assertNotIn("Cart actions:", llm.system_prompt(data.BOOKS, [], role="VS"))
        self.assertIn("Cart actions:", llm.system_prompt(data.BOOKS, [], role="RC"))


if __name__ == "__main__":
    unittest.main()
