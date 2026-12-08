"""RAG for the Ask chat: chunking, the relevance decision, labels, SU-only documents and chat routing.

No Ollama and no network: the model is a fake ``llm.stream_chat``. Stores are temporary."""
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
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from gui import auth, chat_actions, data, financials, llm, rag  # noqa: E402
from gui.data import User  # noqa: E402
from gui.pages.chat import Bubble, ChatPage  # noqa: E402
from gui.session import Session  # noqa: E402
from gui.store import Store  # noqa: E402

app = QApplication.instance() or QApplication([])

SU = User("Sam Super", "sam@example.com", "SU")
RC = User("Rita Reader", "rita@example.com", "RC")
QUESTIONS = json.loads((ROOT / "tests" / "rag_questions.json").read_text(encoding="utf-8"))["questions"]
RAG_PREFIX = "Answered via RAG · source: "


def wait_until(condition, seconds=5):
    end = time.time() + seconds
    while time.time() < end and not condition():
        app.processEvents()
        time.sleep(0.005)
    app.processEvents()
    assert condition(), "timed out"


class FakeModel:
    """Stands in for ``llm.stream_chat``; remembers every call."""

    def __init__(self, *pieces, error=None):
        self.pieces, self.error, self.calls = pieces, error, []

    def __call__(self, messages, **kwargs):
        self.calls.append({"messages": messages, **kwargs})
        if self.error:
            raise self.error
        yield from self.pieces


class DocsTests(unittest.TestCase):
    def test_docs_folder_has_at_least_five_public_documents(self):
        public = [p for p in (ROOT / "docs").glob("*.md")]
        self.assertGreaterEqual(len(public), 5)
        self.assertLessEqual(len(list((ROOT / "docs").rglob("*.md"))), 10)

    def test_chunks_have_source_heading_and_text(self):
        index = rag.DocIndex()
        self.assertGreater(len(index), 20)
        for chunk in index.chunks():
            self.assertTrue(chunk.source.endswith(".md"))
            self.assertTrue(chunk.heading.strip())
            self.assertTrue(chunk.text.strip())
            self.assertLessEqual(len(chunk.text.split()), rag.MAX_CHUNK_WORDS + 40)

    def test_su_documents_are_marked_su_only(self):
        index = rag.DocIndex()
        su = {c.source for c in index.chunks() if c.su_only}
        self.assertEqual(su, {"su/adding_books.md", "su/ai_suggestions.md", "su/financial_reports.md"})
        self.assertFalse({c.source for c in index.chunks(include_su=False)} & su)

    def test_docs_hold_no_money_figures_from_the_store(self):
        # Only rule amounts ($200 VIP threshold, example prices) may appear; revenue comes from the live report.
        import re

        allowed = {"$200", "$12.99", "$0.00", "$10"}
        for path in (ROOT / "docs").rglob("*.md"):
            for amount in re.findall(r"\$[\d,]+(?:\.\d+)?", path.read_text(encoding="utf-8")):
                self.assertIn(amount, allowed, f"{path.name}: {amount}")

    def test_missing_docs_folder_gives_no_hits(self):
        index = rag.DocIndex(Path(tempfile.gettempdir()) / "anjs-no-such-docs-folder")
        self.assertEqual(len(index), 0)
        self.assertEqual(rag.retrieve("How do I become a VIP?", index=index), [])

    def test_only_the_docs_folder_is_indexed(self):
        with tempfile.TemporaryDirectory() as tmp:
            docs = Path(tmp) / "docs"
            docs.mkdir()
            (docs / "a.md").write_text("# A\n\n## Hours\nWe open at nine.\n", encoding="utf-8")
            (Path(tmp) / "secret.md").write_text("# S\n\n## Keys\nzebrafish password hunter2\n", encoding="utf-8")
            (docs / "notes.txt").write_text("zebrafish", encoding="utf-8")
            index = rag.DocIndex(docs)
            self.assertEqual({c.source for c in index.chunks()}, {"a.md"})
            self.assertEqual(index.search("zebrafish hunter2", include_su=True), [])


class RelevanceTests(unittest.TestCase):
    def test_vip_question_retrieves_membership(self):
        hits = rag.retrieve("How do I become a VIP?")
        self.assertIn("membership.md", rag.sources(hits))

    def test_unrelated_question_has_no_hits(self):
        self.assertEqual(rag.retrieve("Who wrote Dracula?"), [])
        self.assertEqual(rag.retrieve("Explain photosynthesis"), [])

    def test_calibration_list_is_classified_correctly(self):
        hits = [q for q in QUESTIONS if q["expect"] == "hit"]
        misses = [q for q in QUESTIONS if q["expect"] == "miss"]
        self.assertGreaterEqual(len(hits), 10)
        self.assertGreaterEqual(len(misses), 10)
        self.assertTrue(any(q["source"].startswith("su/") for q in hits))
        for entry in QUESTIONS:
            found = rag.retrieve(entry["q"], include_su=entry["role"] == "SU")
            with self.subTest(entry["q"]):
                if entry["expect"] == "hit":
                    self.assertIn(entry["source"], rag.sources(found))
                else:
                    self.assertEqual(found, [])

    def test_threshold_can_be_overridden_by_env(self):
        question = "How do I become a VIP?"
        with mock.patch.dict(os.environ, {"ANJS_RAG_MIN_SCORE": "1000"}):
            self.assertEqual(rag.min_score(), 1000.0)
            self.assertEqual(rag.retrieve(question), [])
        with mock.patch.dict(os.environ, {"ANJS_RAG_MIN_SCORE": "junk"}):
            self.assertEqual(rag.min_score(), rag.DEFAULT_MIN_SCORE)

    def test_relevance_decision_uses_the_best_chunk_against_the_threshold(self):
        score = rag.best_score("How do I become a VIP?")
        self.assertTrue(rag.retrieve("How do I become a VIP?", threshold=score - 0.01))
        self.assertEqual(rag.retrieve("How do I become a VIP?", threshold=score + 0.01), [])

    def test_labels(self):
        hits = rag.retrieve("What are your store hours? Do you ship?")
        label = rag.label(hits)
        self.assertTrue(label.startswith(RAG_PREFIX))
        for source in rag.sources(hits):
            self.assertIn(source, label)
        self.assertEqual(rag.label([]), "Answered by the LLM (no local document matched)")

    def test_action_requests_skip_documents(self):
        for text in ("add Dracula to my cart", "Please add it to my basket", "Can you put that in my cart?",
                     "Add the book Dune by Frank Herbert, $12.99, Science Fiction", "I'd like to add a new book to the catalogue."):
            self.assertTrue(rag.is_action_request(text), text)
        for text in ("How do I add a book?", "How can I add something to my cart?", "What fields are required when adding a book?",
                     "Can I add a book as a customer?", "Where is my cart?", "Who is on the team?"):
            self.assertFalse(rag.is_action_request(text), text)
        self.assertTrue(rag.is_action_request("Science Fiction, $12.99", in_book_flow=True))
        self.assertFalse(rag.is_action_request("What are your hours?", in_book_flow=True))


class Shop(unittest.TestCase):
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

    def chat_as(self, user):
        if user is not None:
            self.session.sign_in(user)
        return ChatPage(self.session)

    def ask(self, chat, text, model):
        with mock.patch.object(llm, "stream_chat", model):
            chat.send(text)
            wait_until(lambda: not chat.busy)
        bubble = chat.messages.itemAt(chat.messages.count() - 1).widget()
        assert isinstance(bubble, Bubble)
        return bubble


class DocumentPermissionTests(Shop):
    def test_su_documents_only_for_an_active_su_checked_in_the_store(self):
        self.assertTrue(rag.can_see_su_docs(self.store, SU))
        self.assertFalse(rag.can_see_su_docs(self.store, RC))
        self.assertFalse(rag.can_see_su_docs(self.store, None))
        self.assertFalse(rag.can_see_su_docs(self.store, User("Guest", "", "VS")))
        # a session copy that still says SU, but the store says otherwise
        self.store.set_role(SU.email, "RC")
        self.assertFalse(rag.can_see_su_docs(self.store, SU))
        self.store.set_role(SU.email, "SU")
        self.assertFalse(rag.can_see_su_docs(self.store, User("Fake", "nobody@example.com", "SU")))

    def test_customers_and_guests_never_get_su_chunks(self):
        for entry in QUESTIONS:
            found = rag.retrieve(entry["q"], include_su=False)
            self.assertFalse([c for c in found if c.su_only], entry["q"])
        self.assertFalse([c for c in rag.retrieve("How do I add a book to the catalogue?") if c.su_only])

    def test_how_do_i_add_a_book_su_gets_rag_with_adding_books_doc(self):
        chat = self.chat_as(SU)
        model = FakeModel("Open the Add book tab and fill in the form.")
        bubble = self.ask(chat, "How do I add a book?", model)
        self.assertTrue(bubble.caption.text().startswith(RAG_PREFIX))
        self.assertIn("su/adding_books.md", bubble.caption.text())
        self.assertIn("[su/adding_books.md]", model.calls[0]["messages"][0]["content"])

    def test_same_question_from_a_customer_uses_no_su_document(self):
        for user in (RC, None):
            chat = self.chat_as(user)
            model = FakeModel("Only super-users add books.")
            self.ask(chat, "How do I add a book?", model)
            for call in model.calls:
                self.assertNotIn("su/", json.dumps(call["messages"]))
                self.assertNotIn("Add book tab", json.dumps(call["messages"]))

    def test_customer_cannot_pull_financial_documents_by_asking(self):
        chat = self.chat_as(RC)
        model = FakeModel("I can't help with that.")
        bubble = self.ask(chat, "How do I export orders to CSV for Excel with the monthly chart?", model)
        self.assertNotIn("su/", bubble.caption.text())
        self.assertNotIn("monthly_summary", json.dumps(model.calls[0]["messages"]))


class ChatRoutingTests(Shop):
    def test_local_question_shows_rag_label_and_builds_from_documents(self):
        chat = self.chat_as(RC)
        model = FakeModel("You are promoted at ", "more than 3 purchases or $200.")
        bubble = self.ask(chat, "How do I become a VIP?", model)
        self.assertTrue(bubble.caption.text().startswith(RAG_PREFIX))
        self.assertIn("membership.md", bubble.caption.text())
        self.assertFalse(bubble.caption.isHidden())
        self.assertEqual(bubble.label.text(), "You are promoted at more than 3 purchases or $200.")
        system = model.calls[0]["messages"][0]
        self.assertEqual(system["role"], "system")
        self.assertIn("ONLY the context above", system["content"])
        self.assertEqual(llm.temperature(model.calls[0]["prefs"]), llm.CREATIVITY["focused"])

    def test_unrelated_question_is_delegated_with_the_llm_label(self):
        chat = self.chat_as(RC)
        model = FakeModel("Bram Stoker wrote it.")
        bubble = self.ask(chat, "Who wrote Dracula?", model)
        self.assertEqual(bubble.caption.text(), "Answered by the LLM (no local document matched)")
        self.assertIn("friendly bookseller", model.calls[0]["messages"][0]["content"])  # the normal prompt
        self.assertNotIn("Context from the store", model.calls[0]["messages"][0]["content"])

    def test_label_is_not_fed_back_to_the_model(self):
        chat = self.chat_as(RC)
        model = FakeModel("Reply one.")
        self.ask(chat, "How do I become a VIP?", model)
        self.ask(chat, "Who wrote Dracula?", model)
        self.assertEqual([m["content"] for m in chat._history if m["role"] == "assistant"], ["Reply one.", "Reply one."])
        sent = json.dumps(model.calls[1]["messages"])
        self.assertNotIn("Answered via RAG", sent)
        self.assertNotIn("Answered by the LLM", sent)

    def test_model_cannot_fake_the_label_or_run_actions_in_a_rag_reply(self):
        chat = self.chat_as(RC)
        model = FakeModel("Sure. [[add_to_cart: 2]]")
        self.ask(chat, "How do I become a VIP?", model)
        self.assertEqual(self.session.cart, [])
        self.assertNotIn("[[", chat._history[-1]["content"])

    def test_no_docs_folder_falls_back_to_the_llm_without_crashing(self):
        rag._index = rag.DocIndex(Path(tempfile.gettempdir()) / "anjs-no-such-docs-folder")
        chat = self.chat_as(RC)
        bubble = self.ask(chat, "How do I become a VIP?", FakeModel("Make more than 3 purchases."))
        self.assertEqual(bubble.caption.text(), rag.LLM_LABEL)
        self.assertEqual(chat._history[-1]["content"], "Make more than 3 purchases.")

    def test_ollama_down_with_a_match_shows_the_passage_under_the_rag_label(self):
        chat = self.chat_as(RC)
        model = FakeModel(error=llm.LLMError("Can't reach the local model at http://localhost:11434. Start it with: ollama serve"))
        bubble = self.ask(chat, "How do I become a VIP?", model)
        self.assertTrue(bubble.caption.text().startswith(RAG_PREFIX))
        self.assertIn("more than 3 purchases", bubble.label.text())
        self.assertIn("ollama serve", bubble.label.text())
        self.assertEqual(bubble.label.property("role"), "bubble_bot")
        self.assertFalse(chat.busy)
        self.assertEqual(chat._history[-1]["role"], "assistant")

    def test_ollama_down_without_a_match_is_the_usual_error(self):
        chat = self.chat_as(RC)
        bubble = self.ask(chat, "Who wrote Dracula?", FakeModel(error=llm.LLMError("Can't reach the local model")))
        self.assertEqual(bubble.label.property("role"), "bubble_error")
        self.assertEqual(bubble.label.text(), "Can't reach the local model")
        self.assertTrue(bubble.caption.isHidden())
        self.assertEqual(chat._history, [])

    # --- existing action flows must still work, even when the words match a document ---------
    def test_cart_request_to_the_model_only_offers_a_button(self):
        chat = self.chat_as(RC)
        model = FakeModel("Here you go. [[suggest: 2]]")
        bubble = self.ask(chat, "Sounds great, can you put it in my basket?", model)
        self.assertEqual(self.session.cart, [])
        self.assertEqual(len([b for b in bubble.findChildren(QPushButton) if b.text().startswith("Add to cart")]), 1)
        self.assertEqual(bubble.caption.text(), rag.LLM_LABEL)
        self.assertIn("Cart actions:", model.calls[0]["messages"][0]["content"])

    def test_explicit_cart_request_is_handled_by_the_app_with_a_button(self):
        chat = self.chat_as(RC)
        model = FakeModel("unused")
        self.ask(chat, f"add {data.BOOKS[0].title} to my cart", model)
        self.assertEqual(model.calls, [])
        self.assertEqual(self.session.cart, [])

    def test_how_do_i_add_to_cart_is_a_question_for_the_documents(self):
        chat = self.chat_as(RC)
        model = FakeModel("It can add a book you name.")
        bubble = self.ask(chat, "What can the assistant do with my cart?", model)
        self.assertTrue(bubble.caption.text().startswith(RAG_PREFIX))
        self.assertEqual(self.session.cart, [])

    def test_su_add_book_request_still_produces_a_draft(self):
        chat = self.chat_as(SU)
        drafts = []
        chat.book_draft_ready.connect(drafts.append)
        marker = ('[[add_book: {"title": "Dune", "author": "Frank Herbert", "price": 12.99, '
                  '"category": "Science Fiction", "description": "A desert planet epic.", "year": 1965}]]')
        model = FakeModel("Here is the draft. " + marker)
        bubble = self.ask(chat, "Add the book Dune by Frank Herbert, $12.99, Science Fiction, a desert planet epic", model)
        self.assertEqual(len(drafts), 1)
        self.assertEqual(drafts[0]["title"], "Dune")
        self.assertEqual(bubble.caption.text(), rag.LLM_LABEL)
        prompt = model.calls[0]["messages"][0]["content"]
        self.assertIn("Adding books (super-user only):", prompt)
        self.assertNotIn("[[add_book", bubble.label.text())

    def test_su_missing_fields_are_asked_for_and_the_follow_up_reaches_the_model(self):
        chat = self.chat_as(SU)
        drafts = []
        chat.book_draft_ready.connect(drafts.append)
        model = FakeModel('[[add_book: {"title": "Dune", "author": "Frank Herbert"}]]')
        bubble = self.ask(chat, "I'd like to add a new book to the catalogue.", model)
        self.assertEqual(drafts, [])
        # the assistant's reply is a draft with fields missing, so the app asks for them
        bubble = self.ask(chat, "Dune by Frank Herbert", model)
        self.assertIn("I still need the book's price, category and description", bubble.label.text())
        self.assertEqual(len(model.calls), 2)  # both turns went to the model, neither to the documents
        self.assertTrue(all("Adding books (super-user only):" in c["messages"][0]["content"] for c in model.calls))
        # an answer statement mid-flow is still not treated as a document question
        followup = FakeModel("")
        self.ask(chat, "Science Fiction, $12.99, a desert planet epic", followup)
        self.assertTrue(followup.calls)
        self.assertNotIn("Context from the store", followup.calls[0]["messages"][0]["content"])

    def test_su_financial_shortcut_keeps_precedence(self):
        chat = self.chat_as(SU)
        model = FakeModel("unused")
        bubble = self.ask(chat, "What is the total revenue?", model)
        self.assertEqual(model.calls, [])
        self.assertIn("total revenue", bubble.label.text())
        rc_chat = ChatPage(Session(self.store))
        rc_chat.session.sign_in(RC)
        bubble = self.ask(rc_chat, "total revenue", model)
        self.assertIn("restricted", bubble.label.text())
        self.assertEqual(model.calls, [])

    def test_su_asking_for_revenue_ideas_gets_playbook_and_live_report(self):
        chat = self.chat_as(SU)
        model = FakeModel("Focus on guest conversion.")
        bubble = self.ask(chat, "How can I convert guest shoppers into members?", model)
        self.assertIn("su/ai_suggestions.md", bubble.caption.text())
        system = model.calls[0]["messages"][0]["content"]
        self.assertIn("Live bookstore report", system)
        self.assertNotIn("rita@example.com", system)


class PlaybookTests(Shop):
    def test_ai_prompt_includes_playbook_and_stays_free_of_customer_data(self):
        report = financials.ai_report(self.store, SU)
        system = financials.ai_messages(report)[0]["content"]
        self.assertIn("Playbook of levers", system)
        self.assertNotIn("rita@example.com", system)
        self.assertNotIn("Rita Reader", system)
        plain = financials.ai_messages(report, playbook=False)[0]["content"]
        self.assertNotIn("Playbook of levers", plain)

    def test_playbook_follows_the_insights(self):
        report = {"rule_based_insights": ["Guest conversion: 12 orders came from guest email addresses; 2 later created an account."]}
        self.assertIn("Guest conversion", financials.playbook_text(report))
        report = {"rule_based_insights": ["Trending down: Fiction revenue is down 20% over the last 3 months."]}
        self.assertIn("Falling categories", financials.playbook_text(report))

    def test_playbook_is_not_served_without_an_su_report(self):
        with self.assertRaises(PermissionError):
            financials.ai_report(self.store, RC)


if __name__ == "__main__":
    unittest.main()
