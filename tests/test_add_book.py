"""Issue #14: the SU adds books (form, Open Library, AI assistant) and manages SU accounts."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("ANJS_CATALOG", "sample")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PySide6.QtWidgets import QApplication  # noqa: E402

from gui import accounts_admin, auth, catalog_admin, data, llm, openlibrary, search  # noqa: E402
from gui.app import MainWindow  # noqa: E402
from gui.data import User  # noqa: E402
from gui.store import Store  # noqa: E402

app = QApplication.instance() or QApplication([])

SU = User("Sam Super", "sam@example.com", "SU")
RC = User("Rita Reader", "rita@example.com", "RC")
DUNE = {
    "title": "Dune",
    "author": "Frank Herbert",
    "price": "$12.99",
    "category": "Science Fiction",
    "description": "A desert planet, a spice everyone wants and a family caught in the middle.",
    "year": "1965",
}


class CatalogSandbox(unittest.TestCase):
    """Each test gets its own user_books.json and the original catalogue back afterwards."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.books_file = Path(folder.name) / "user_books.json"
        patcher = mock.patch.object(data, "USER_BOOKS_FILE", self.books_file)
        patcher.start()
        self.addCleanup(patcher.stop)
        books, categories, by_id = list(data.BOOKS), list(data.CATEGORIES), dict(data._BY_ID)

        def restore():
            data.BOOKS[:] = books
            data.CATEGORIES[:] = categories
            data._BY_ID.clear()
            data._BY_ID.update(by_id)
            search.reset_index()

        self.addCleanup(restore)
        self.store = Store(Path(folder.name) / "store.json")


class ValidationTests(unittest.TestCase):
    def test_clean_book(self):
        fields = catalog_admin.clean_book({**DUNE, "category": "fiction", "title": "  Dune  "})
        self.assertEqual(fields["title"], "Dune")
        self.assertEqual(fields["price"], 12.99)
        self.assertEqual(fields["year"], 1965)
        self.assertEqual(fields["category"], "Fiction")  # reuses the existing shelf's spelling
        self.assertIsNone(catalog_admin.clean_book({**DUNE, "year": ""})["year"])

    def test_every_problem_is_reported(self):
        with self.assertRaises(catalog_admin.BookFormError) as caught:
            catalog_admin.clean_book({"price": "0", "year": "abc", "category": "All"})
        self.assertEqual(set(caught.exception.errors), {"title", "author", "price", "category", "description", "year"})
        for price in ("-3", "free", "99999"):
            with self.assertRaises(catalog_admin.BookFormError, msg=price):
                catalog_admin.clean_book({**DUNE, "price": price})

    def test_missing_fields(self):
        self.assertEqual(catalog_admin.missing_fields({"title": "Dune", "author": " "}), ["author", "price", "category", "description"])
        self.assertEqual(catalog_admin.missing_fields(DUNE), [])
        self.assertIn("price and description", catalog_admin.missing_message(["price", "description"]))


class AddBookTests(CatalogSandbox):
    def test_only_su_can_add(self):
        for user in (None, RC, User("Vee", "v@example.com", "VC"), User("Guest", "", "VS")):
            with self.assertRaises(PermissionError):
                catalog_admin.add_book(user, DUNE)
        self.assertFalse(self.books_file.exists())

    def test_add_search_and_persist(self):
        book = catalog_admin.add_book(SU, DUNE)
        self.assertGreaterEqual(book.id, data.LOCAL_ID_START)
        self.assertIs(data.book_by_id(book.id), book)
        self.assertIn(book, data.search("dune"))
        self.assertIn(book, data.search("herbert"))
        self.assertIn("Science Fiction", data.CATEGORIES)
        self.assertEqual(data.books_in("Science Fiction"), [book])
        self.assertIn(f"[id {book.id}]", llm.system_prompt(data.BOOKS, role="SU", query="dune"))

        saved = json.loads(self.books_file.read_text())["books"]
        self.assertEqual(saved[0]["title"], "Dune")
        self.assertEqual(saved[0]["added_by"], SU.email)
        reloaded = data.load_user_books(self.books_file)
        self.assertEqual([(b.id, b.title, b.price, b.year) for b in reloaded], [(book.id, "Dune", 12.99, 1965)])

    def test_ids_increase_and_duplicates_are_refused(self):
        first = catalog_admin.add_book(SU, DUNE)
        second = catalog_admin.add_book(SU, {**DUNE, "title": "Dune Messiah"})
        self.assertEqual(second.id, first.id + 1)
        with self.assertRaises(ValueError):
            catalog_admin.add_book(SU, {**DUNE, "title": "dune", "author": "frank  herbert"})


class FindOnlineTests(unittest.TestCase):
    def test_found(self):
        info = openlibrary.BookInfo("/works/OL1W", "Spice and sand.", 4.2, 100, 1965)
        with mock.patch.object(openlibrary, "lookup", return_value=info) as lookup:
            self.assertEqual(catalog_admin.find_online("Dune", "Herbert"), {"description": "Spice and sand.", "year": 1965})
        lookup.assert_called_once_with("Dune", "Herbert")

    def test_friendly_errors(self):
        no_text = openlibrary.BookInfo("/works/OL1W", "", None, 0, None)
        cases = [
            mock.patch.object(openlibrary, "lookup", return_value=None),
            mock.patch.object(openlibrary, "lookup", return_value=no_text),
            mock.patch.object(openlibrary, "lookup", side_effect=openlibrary.OpenLibraryError("down")),
        ]
        for patcher in cases:
            with patcher, self.assertRaises(LookupError):
                catalog_admin.find_online("Dune", "Herbert")
        with self.assertRaises(LookupError):
            catalog_admin.find_online("  ")


class AssistantMarkerTests(unittest.TestCase):
    def test_extract_and_strip(self):
        reply = 'Here it is.\n[[add_book: {"title": "Dune", "author": "Frank Herbert", "price": 12.99}]]'
        self.assertEqual(catalog_admin.extract_draft(reply), {"title": "Dune", "author": "Frank Herbert", "price": 12.99})
        self.assertEqual(catalog_admin.strip_markers(reply), "Here it is.")
        self.assertEqual(catalog_admin.extract_draft("[[add_book: {not json}]]"), {})
        self.assertIsNone(catalog_admin.extract_draft("No marker here."))
        self.assertEqual(catalog_admin.strip_markers('Ok [[add_book: {"title": "Du', streaming=True), "Ok")

    def test_only_su_prompt_has_book_rules(self):
        self.assertIn("Adding books (super-user only):", llm.system_prompt(data.BOOKS, role="SU"))
        for role in ("RC", "VC", "VS"):
            self.assertNotIn("add_book", llm.system_prompt(data.BOOKS, role=role))


class AccountsAdminTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "store.json")
        auth.register(self.store, "Sam Super", SU.email, "password123")
        self.store.set_role(SU.email, "SU")
        auth.register(self.store, "Rita Reader", RC.email, "password123")

    def test_customers_cannot_manage_accounts(self):
        for actor in (None, RC):
            with self.assertRaises(PermissionError):
                accounts_admin.make_super_user(self.store, actor, RC.email)
            with self.assertRaises(PermissionError):
                accounts_admin.create_super_user(self.store, actor, "X", "x@example.com", "password123")
        # A session that still says SU after the store demoted it is refused too.
        self.store.set_role(SU.email, "RC")
        with self.assertRaises(PermissionError):
            accounts_admin.list_accounts(self.store, SU)

    def test_promote_and_demote(self):
        accounts_admin.make_super_user(self.store, SU, RC.email)
        self.assertEqual(self.store.get_user(RC.email)["role"], "SU")
        with self.assertRaises(ValueError):
            accounts_admin.make_super_user(self.store, SU, RC.email)  # already SU
        with self.assertRaises(ValueError):
            accounts_admin.remove_super_user(self.store, SU, SU.email)  # not yourself
        accounts_admin.remove_super_user(self.store, SU, RC.email)
        self.assertEqual(self.store.get_user(RC.email)["role"], "RC")
        roles = {a["email"]: a["role"] for a in accounts_admin.list_accounts(self.store, SU)}
        self.assertEqual(roles, {SU.email: "SU", RC.email: "RC"})

    def test_last_su_and_suspended_accounts(self):
        other = User("Olga", "olga@example.com", "SU")
        accounts_admin.create_super_user(self.store, SU, other.name, other.email, "password123")
        accounts_admin.remove_super_user(self.store, other, SU.email)
        with self.assertRaises(PermissionError):  # Sam is no longer an SU
            accounts_admin.remove_super_user(self.store, SU, other.email)
        self.store.update_user(RC.email, lambda r: r.__setitem__("suspended", True))
        with self.assertRaises(ValueError):
            accounts_admin.make_super_user(self.store, other, RC.email)

    def test_create_super_user_signs_in(self):
        accounts_admin.create_super_user(self.store, SU, "New Admin", "New@Example.com", "password123")
        user = auth.authenticate_password(self.store, "new@example.com", "password123")
        self.assertEqual(user.role, "SU")
        with self.assertRaises(auth.AuthError):
            accounts_admin.create_super_user(self.store, SU, "Dup", RC.email, "password123")
        with self.assertRaises(auth.AuthError):
            accounts_admin.create_super_user(self.store, SU, "Short", "s@example.com", "short")

    def test_promote_script(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import create_su

        self.assertIn("No account", create_su.promote(self.store, "nobody@example.com"))
        self.assertIn("now a super-user", create_su.promote(self.store, " RITA@example.com "))
        self.assertEqual(self.store.get_user(RC.email)["role"], "SU")
        self.assertIn("already", create_su.promote(self.store, RC.email))


class AddBookGuiTests(CatalogSandbox):
    def setUp(self):
        super().setUp()
        self.win = MainWindow(self.store)
        self.addCleanup(self.win.close)
        self.shell = self.win.shell

    def sign_in(self, user: User) -> None:
        self.win._on_signed_in(user)

    def test_only_su_gets_the_tab(self):
        self.assertNotIn("addbook", self.shell.nav.keys())
        self.sign_in(RC)
        self.assertNotIn("addbook", self.shell.nav.keys())
        self.shell.show_tab("addbook")
        self.assertNotEqual(self.shell.current_tab(), "addbook")
        self.sign_in(SU)
        self.assertEqual(self.shell.nav.keys()[-2:], ["addbook", "account"])
        self.shell.show_tab("addbook")
        self.assertEqual(self.shell.current_tab(), "addbook")
        self.win.session.sign_out()
        self.assertNotEqual(self.shell.current_tab(), "addbook")

    def test_form_adds_book_everywhere(self):
        self.sign_in(SU)
        page = self.shell.add_book
        page.title.setText("Dune")
        page.author.setText("Frank Herbert")
        page.price.setText("12.99")
        page.category.setCurrentText("Science Fiction")
        page.description.setPlainText(DUNE["description"])
        book = page.submit()
        self.assertIsNotNone(book)
        self.assertEqual(page.title.text(), "")
        self.assertIn("Science Fiction", self.shell.home.chips)  # new category chip without a restart
        self.shell.home.search.setText("dune")
        self.assertEqual(self.shell.home.grid.count(), 1)
        self.assertTrue(page.view_btn.isVisibleTo(page))

    def test_form_shows_field_errors(self):
        self.sign_in(SU)
        page = self.shell.add_book
        page.title.setText("Dune")
        page.price.setText("0")
        self.assertIsNone(page.submit())
        for key in ("author", "price", "description"):
            self.assertTrue(page.errors[key].isVisibleTo(page), key)
        self.assertFalse(page.errors["title"].isVisibleTo(page))
        self.assertFalse(self.books_file.exists())

    def test_assistant_fills_form_only_when_complete(self):
        self.sign_in(SU)
        chat = self.shell.chat
        reply = chat._finish_reply('Sure.\n[[add_book: {"title": "Dune", "author": "Frank Herbert"}]]')
        self.assertIn("price, category and description", reply)
        self.assertNotIn("[[add_book", reply)
        self.assertNotEqual(self.shell.current_tab(), "addbook")

        draft = json.dumps({**DUNE, "price": 12.99})
        reply = chat._finish_reply(f"All set.\n[[add_book: {draft}]]")
        self.assertIn("Add book", reply)
        self.assertEqual(self.shell.current_tab(), "addbook")
        page = self.shell.add_book
        self.assertEqual((page.title.text(), page.price.text(), page.year.text()), ("Dune", "12.99", "1965"))
        self.assertFalse(self.books_file.exists())  # nothing saved until the SU presses Add book

    def test_customers_cannot_use_book_marker(self):
        self.sign_in(RC)
        reply = self.shell.chat._finish_reply(f"Ok.\n[[add_book: {json.dumps(DUNE)}]]")
        self.assertEqual(reply, "Ok.")
        self.assertNotEqual(self.shell.current_tab(), "addbook")

    def test_use_the_assistant_button(self):
        self.sign_in(SU)
        self.shell.show_tab("addbook")
        self.shell.add_book.assistant_btn.click()
        self.assertEqual(self.shell.current_tab(), "ask")
        self.assertEqual(self.shell.chat.input.text(), "I'd like to add a new book to the catalogue.")


if __name__ == "__main__":
    unittest.main()
