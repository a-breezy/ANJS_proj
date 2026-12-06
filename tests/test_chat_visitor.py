"""Visitors can use Ask and add books to a guest cart."""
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

    def test_explicit_add_works_for_visitor(self):
        self.chat.send(f"add {data.BOOKS[0].title} to my cart")
        self.assertEqual(self.session.cart, [data.BOOKS[0]])

    def test_model_marker_runs_for_visitor(self):
        reply = self.chat._finish_reply(f"Try this one.\n[[add_to_cart: {data.BOOKS[0].id}]]")
        self.assertEqual(self.session.cart, [data.BOOKS[0]])
        self.assertNotIn("[[add_to_cart", reply)

    def test_visitor_prompt_has_cart_rules(self):
        prompt = llm.system_prompt(data.BOOKS, [], role="VS")
        self.assertIn("Cart actions:", prompt)
        self.assertNotIn("Visitors cannot add books", prompt)


if __name__ == "__main__":
    unittest.main()
