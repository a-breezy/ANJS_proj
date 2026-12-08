"""The app shell: a content area above a bottom navigation bar.

There is one shell for everybody. Its tabs follow the session: visitors get
Home / Search / Ask / Cart / Sign in, and signed-in users get Orders and
Account in place of Sign in. Guests can buy too, but have no history.
Super-users run the store instead of shopping: their bar is Home / Search /
Ask / Financials / Add book / Account, with no Cart or Orders.
"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QStackedWidget, QVBoxLayout

from .pages.account import AccountPage
from .pages.add_book import AddBookPage
from .pages.book import BookPage
from .pages.cart import CartPage
from .pages.chat import ChatPage
from .pages.financials import FinancialsPage
from .pages.home import HomePage
from .pages.orders import OrdersPage
from .session import Session
from .widgets import NavBar, Page

GUEST_TABS = [("home", "Home", "home"), ("search", "Search", "search"), ("ask", "Ask", "bubble"), ("cart", "Cart", "cart"), ("signin", "Sign in", "user")]
USER_TABS = [
    ("home", "Home", "home"),
    ("search", "Search", "search"),
    ("ask", "Ask", "bubble"),
    ("cart", "Cart", "cart"),
    ("orders", "Orders", "bag"),
    ("account", "Account", "user"),
]
SU_TABS = [
    ("home", "Home", "home"),
    ("search", "Search", "search"),
    ("ask", "Ask", "bubble"),
    ("financials", "Financials", "chart"),
    ("addbook", "Add book", "book_plus"),
    ("account", "Account", "user"),
]
_MEMBERS_ONLY = {"orders", "account"}
_SU_ONLY = {"addbook", "financials"}
_NOT_SU = {"cart", "orders"}  # super-users don't shop


class AppShell(Page):
    sign_in_requested = Signal()
    sign_up_requested = Signal()
    sign_out_requested = Signal()

    def __init__(self, session: Session) -> None:
        super().__init__()
        self.session = session
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.stack = QStackedWidget()
        self.home = HomePage(session)
        self.chat = ChatPage(session)
        self.cart = CartPage(session)
        self.orders = OrdersPage(session)
        self.account = AccountPage(session)
        self.book = BookPage(session)
        self.add_book = AddBookPage(session)
        self.financials = FinancialsPage(session)
        self._pages = {
            "home": self.home,
            "ask": self.chat,
            "cart": self.cart,
            "orders": self.orders,
            "account": self.account,
            "book": self.book,
            "addbook": self.add_book,
            "financials": self.financials,
        }
        self._book_from = "home"  # tab to return to from the book page
        for page in self._pages.values():
            self.stack.addWidget(page)
        col.addWidget(self.stack, 1)
        self.nav = NavBar(GUEST_TABS)
        self.nav.selected.connect(self.show_tab)
        col.addWidget(self.nav)

        self.home.sign_in_requested.connect(self.sign_in_requested)
        self.home.sign_up_requested.connect(self.sign_up_requested)
        self.home.cart_requested.connect(lambda: self.show_tab("cart"))
        self.home.orders_requested.connect(lambda: self.show_tab("orders"))
        self.home.book_requested.connect(self.show_book)
        self.book.back_requested.connect(lambda: self.show_tab(self._book_from))
        self.book.sign_in_requested.connect(self.sign_in_requested)
        self.cart.checked_out.connect(self._after_checkout)
        self.account.sign_out_requested.connect(self.sign_out_requested)
        self.add_book.assistant_requested.connect(self.ask_assistant)
        self.add_book.book_requested.connect(self.show_book)
        self.chat.book_draft_ready.connect(self.show_add_book)
        self.chat.book_requested.connect(self.show_book)
        session.catalog_changed.connect(self.home.catalog_changed)
        session.user_changed.connect(self.chat.reset)
        session.user_changed.connect(self._sync_tabs)
        self._sync_tabs()

    def reset(self) -> None:
        self.home.reset()
        self.chat.reset()
        self.show_tab("home")

    def current_tab(self) -> str:
        return next(k for k, page in self._pages.items() if page is self.stack.currentWidget())

    def show_tab(self, key: str) -> None:
        if key == "signin" or (key in _MEMBERS_ONLY and not self.session.signed_in):
            self.nav.set_current(self.current_tab())
            self.sign_in_requested.emit()
            return
        if (key in _SU_ONLY and not self._is_su()) or (key in _NOT_SU and self._is_su()):
            self.nav.set_current(self.current_tab())
            return
        if key == "search":
            self.stack.setCurrentWidget(self.home)
            self.nav.set_current("search")
            self.home.focus_search()
            return
        if key == "book":
            # Not a nav tab: keep the tab the book was opened from highlighted
            self.stack.setCurrentWidget(self.book)
            self.nav.set_current(self._book_from)
            return
        if key == "home":
            self.home.search.clearFocus()
        self.stack.setCurrentWidget(self._pages[key])
        self.nav.set_current(key)

    def show_book(self, book) -> None:
        current = self.current_tab()
        if current != "book":
            self._book_from = "search" if current == "home" and self.home.search.text().strip() else current
        self.book.show_book(book)
        self.show_tab("book")

    def show_add_book(self, draft: dict | None = None) -> None:
        """Open Add book, filled in from the assistant's draft when there is one."""
        if not self._is_su():
            return
        if draft:
            self.add_book.fill(draft)
        self.show_tab("addbook")

    def ask_assistant(self, text: str) -> None:
        """Open Ask with ``text`` ready to send (from Add book's "Use the assistant")."""
        self.show_tab("ask")
        self.chat.input.setText(text)
        self.chat.input.setFocus()

    def _is_su(self) -> bool:
        return self.session.user is not None and self.session.user.can_manage_books

    def _after_checkout(self, _order) -> None:
        if self.session.signed_in:
            self.show_orders("tracking")
        else:
            self.show_tab("home")

    def show_orders(self, tab: str) -> None:
        self.orders.show_tab(tab)
        self.show_tab("orders")

    def _sync_tabs(self) -> None:
        if self._is_su():
            self.nav.set_items(SU_TABS)
        else:
            self.nav.set_items(USER_TABS if self.session.signed_in else GUEST_TABS)
        current = self.current_tab()
        if (
            (current in _MEMBERS_ONLY and not self.session.signed_in)
            or (current in _SU_ONLY and not self._is_su())
            or (current in _NOT_SU and self._is_su())
        ):
            current = "home"
        self.show_tab(current)
