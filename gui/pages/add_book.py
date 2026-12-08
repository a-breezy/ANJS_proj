"""Add book tab (super-users only): put a new book in the catalogue.

The SU types the title, author, price, category and description, or gets
help filling them in:

* **Find online** fetches the description and year from Open Library.
* **Write with AI** asks the local model for a short description.
* **Use the assistant** opens the Ask tab, where the assistant asks for anything
  missing and then fills in this form (see :meth:`AddBookPage.fill`).

Nothing is saved until the SU presses **Add book**. The checks themselves live
in :mod:`gui.catalog_admin`. Slow lookups run on a background thread so the
window stays responsive.
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from .. import catalog_admin, data, llm
from ..session import Session
from ..widgets import Page, make_button, make_label, scroll_column
from .preferences import set_status

ASSISTANT_STARTER = "I'd like to add a new book to the catalogue."


class _Bridge(QObject):
    """Carries lookup results from worker threads back to the GUI thread."""

    found = Signal(int, dict)
    described = Signal(int, str)
    failed = Signal(int, str)


def _emit(signal, *args) -> None:
    try:
        signal.emit(*args)
    except RuntimeError:  # the page was closed while the lookup ran
        pass


def _find_online(bridge: _Bridge, request_id: int, title: str, author: str) -> None:
    try:
        _emit(bridge.found, request_id, catalog_admin.find_online(title, author))
    except LookupError as exc:
        _emit(bridge.failed, request_id, str(exc))
    except Exception as exc:  # noqa: BLE001 - report anything else in the form
        _emit(bridge.failed, request_id, f"The lookup failed: {exc}")


def _write_with_ai(bridge: _Bridge, request_id: int, title: str, author: str, category: str) -> None:
    try:
        text = "".join(llm.stream_chat(catalog_admin.description_messages(title, author, category)))
    except llm.LLMError as exc:
        _emit(bridge.failed, request_id, str(exc))
    except Exception as exc:  # noqa: BLE001
        _emit(bridge.failed, request_id, f"Something went wrong talking to the model: {exc}")
    else:
        text = text.strip().strip('"“”')
        if text:
            _emit(bridge.described, request_id, text)
        else:
            _emit(bridge.failed, request_id, "The model didn't write anything. Try again.")


def _line(placeholder: str = "", max_length: int | None = None) -> QLineEdit:
    field = QLineEdit()
    field.setPlaceholderText(placeholder)
    field.setFixedHeight(44)
    if max_length:
        field.setMaxLength(max_length)
    return field


class AddBookPage(Page):
    book_added = Signal(object)  # data.Book
    book_requested = Signal(object)  # "View book" after adding
    assistant_requested = Signal(str)  # open Ask with this text ready to send

    def __init__(self, session: Session) -> None:
        super().__init__()
        self.session = session
        self.last_added: data.Book | None = None
        self._request_id = 0
        self._bridge = _Bridge(self)
        self._bridge.found.connect(self._on_found)
        self._bridge.described.connect(self._on_described)
        self._bridge.failed.connect(self._on_failed)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll, col = scroll_column(max_width=640)
        outer.addWidget(scroll)

        col.addWidget(make_label("Add a book", "h2"))
        col.addWidget(make_label(
            "Fill in the details yourself, look the description up online, or let the assistant do it.",
            "muted", wrap=True,
        ))
        self.assistant_btn = make_button("Use the assistant", "outline", height=40)
        self.assistant_btn.clicked.connect(lambda: self.assistant_requested.emit(ASSISTANT_STARTER))
        col.addWidget(self.assistant_btn, 0, Qt.AlignmentFlag.AlignLeft)

        self.errors: dict[str, QWidget] = {}
        self.title = self._field(col, "title", "Title", _line(max_length=catalog_admin.MAX_TITLE))
        self.author = self._field(col, "author", "Author", _line(max_length=catalog_admin.MAX_AUTHOR))

        row = QHBoxLayout()
        row.setSpacing(12)
        self.price = _line("12.99", max_length=10)
        self.year = _line("1965", max_length=4)
        self.category = QComboBox()
        self.category.setEditable(True)  # pick a shelf or type a new one
        self.category.setFixedHeight(44)
        self.category.setProperty("role", "field")
        self.category.lineEdit().setMaxLength(catalog_admin.MAX_CATEGORY)
        for key, label, widget in (("price", "Price (USD)", self.price), ("category", "Category", self.category), ("year", "Year (optional)", self.year)):
            box = QVBoxLayout()
            box.setSpacing(6)
            self._field(box, key, label, widget)
            box.addStretch()  # keep the three fields lined up when one shows an error
            row.addLayout(box, 2 if key == "category" else 1)
        col.addLayout(row)

        self.description = QPlainTextEdit()
        self.description.setPlaceholderText("What the book is about and who would enjoy it.")
        self.description.setMinimumHeight(150)
        self.description.setProperty("role", "field")
        self._field(col, "description", "Description", self.description)

        helpers = QHBoxLayout()
        self.find_btn = make_button("Find online", "outline", height=40)
        self.find_btn.setToolTip("Look up the description and year on Open Library")
        self.find_btn.clicked.connect(self.find_online)
        self.ai_btn = make_button("Write with AI", "outline", height=40)
        self.ai_btn.setToolTip(f"Ask the local model ({llm.MODEL}) for a short description")
        self.ai_btn.clicked.connect(self.write_with_ai)
        helpers.addWidget(self.find_btn)
        helpers.addWidget(self.ai_btn)
        helpers.addStretch()
        col.addLayout(helpers)
        self.helper_status = make_label("", "muted", wrap=True)
        self.helper_status.hide()
        col.addWidget(self.helper_status)

        self.status = make_label("", "error", wrap=True)
        self.status.hide()
        col.addWidget(self.status)
        actions = QHBoxLayout()
        self.add_btn = make_button("Add book", "primary", height=46)
        self.add_btn.clicked.connect(self.submit)
        self.view_btn = make_button("View book", "outline", height=46)
        self.view_btn.clicked.connect(lambda: self.last_added and self.book_requested.emit(self.last_added))
        self.view_btn.hide()
        self.clear_btn = make_button("Clear", "outline", height=46)
        self.clear_btn.clicked.connect(self.clear)
        actions.addWidget(self.add_btn)
        actions.addWidget(self.view_btn)
        actions.addWidget(self.clear_btn)
        actions.addStretch()
        col.addLayout(actions)
        col.addStretch()

        session.user_changed.connect(self._on_user_changed)
        session.catalog_changed.connect(self._load_categories)
        self._load_categories()

    # --- building ---------------------------------------------------------
    def _field(self, layout, key: str, label: str, widget: QWidget) -> QWidget:
        layout.addWidget(make_label(label, "field"))
        layout.addWidget(widget)
        error = make_label("", "error", wrap=True)
        error.hide()
        layout.addWidget(error)
        self.errors[key] = error
        return widget

    def _load_categories(self) -> None:
        current = self.category.currentText()
        self.category.blockSignals(True)
        self.category.clear()
        self.category.addItems([c for c in data.CATEGORIES if c != "All"])
        self.category.setCurrentText(current)
        self.category.blockSignals(False)

    # --- public -----------------------------------------------------------
    def values(self) -> dict:
        return {
            "title": self.title.text(),
            "author": self.author.text(),
            "price": self.price.text(),
            "category": self.category.currentText(),
            "year": self.year.text(),
            "description": self.description.toPlainText(),
        }

    def fill(self, draft: dict) -> None:
        """Fill the form from the assistant's draft; the SU still presses Add book."""
        self.clear()
        self.title.setText(str(draft.get("title") or ""))
        self.author.setText(str(draft.get("author") or ""))
        price = catalog_admin.parse_price(draft.get("price"))
        self.price.setText(f"{price:.2f}" if price is not None else str(draft.get("price") or ""))
        self.category.setCurrentText(str(draft.get("category") or ""))
        self.year.setText(str(draft.get("year") or ""))
        self.description.setPlainText(str(draft.get("description") or ""))
        self._helper("Filled in by the assistant. Check every field, then press Add book.")

    def clear(self) -> None:
        self._request_id += 1  # ignore lookups still running
        for field in (self.title, self.author, self.price, self.year):
            field.clear()
        self.category.setCurrentIndex(0)
        self.description.clear()
        self._clear_errors()
        self.helper_status.hide()
        self.view_btn.hide()
        self._set_busy(False)

    def submit(self) -> data.Book | None:
        self._clear_errors()
        try:
            book = self.session.add_book(self.values())
        except PermissionError as exc:
            set_status(self.status, str(exc))
            return None
        except catalog_admin.BookFormError as exc:
            for key, message in exc.errors.items():
                self.errors[key].setText(message)
                self.errors[key].show()
            set_status(self.status, "Fix the highlighted fields.")
            return None
        except (ValueError, OSError) as exc:
            set_status(self.status, str(exc))
            return None
        self.clear()
        self.last_added = book
        set_status(self.status, f"Added “{book.title}”. It's now in Home, search and the Ask catalogue.", ok=True)
        self.view_btn.show()
        self.book_added.emit(book)
        return book

    def find_online(self) -> None:
        if not self.title.text().strip():
            self._helper("Enter the title (and ideally the author) first.")
            return
        self._start("Looking it up on Open Library…")
        threading.Thread(
            target=_find_online,
            args=(self._bridge, self._request_id, self.title.text(), self.author.text()),
            daemon=True,
        ).start()

    def write_with_ai(self) -> None:
        if not self.title.text().strip() or not self.author.text().strip():
            self._helper("Enter the title and author first, so the AI knows which book to describe.")
            return
        self._start(f"Asking {llm.MODEL} for a description…")
        threading.Thread(
            target=_write_with_ai,
            args=(self._bridge, self._request_id, self.title.text(), self.author.text(), self.category.currentText()),
            daemon=True,
        ).start()

    # --- internals --------------------------------------------------------
    def _on_user_changed(self) -> None:
        self.clear()
        self.status.hide()
        self.last_added = None

    def _start(self, message: str) -> None:
        self._request_id += 1
        self._set_busy(True)
        self._helper(message)

    def _set_busy(self, busy: bool) -> None:
        self.find_btn.setEnabled(not busy)
        self.ai_btn.setEnabled(not busy)

    def _helper(self, message: str) -> None:
        self.helper_status.setText(message)
        self.helper_status.setVisible(bool(message))

    def _clear_errors(self) -> None:
        for label in self.errors.values():
            label.hide()
        self.status.hide()

    def _on_found(self, request_id: int, info: dict) -> None:
        if request_id != self._request_id:
            return
        self._set_busy(False)
        self.description.setPlainText(info["description"])
        if info.get("year") and not self.year.text().strip():
            self.year.setText(str(info["year"]))
        self._helper("Description from Open Library. Read it over before adding the book.")

    def _on_described(self, request_id: int, text: str) -> None:
        if request_id != self._request_id:
            return
        self._set_busy(False)
        self.description.setPlainText(text)
        self._helper("Written by the AI. Check it's accurate before adding the book.")

    def _on_failed(self, request_id: int, message: str) -> None:
        if request_id != self._request_id:
            return
        self._set_busy(False)
        self._helper(message)
