"""Super-user (SU) tools for adding books to the catalogue (issue #14).

New books are saved to ``catalog/user_books.json`` (see :data:`gui.data.USER_BOOKS_FILE`),
never to the generated ``catalog.json``, and join the running catalogue at once:
Home, the category chips, search and the Ask prompt all see them without a restart.

The same rules check every way a book can arrive: the Add book form, the
"find it online" lookup, and the Ask assistant. The assistant asks the SU for
anything missing, and the app checks again, so a book is never saved with a
required field left out. Only an SU can save one: :func:`add_book` raises
PermissionError for anyone else.

Nothing here depends on Qt, so it is easy to test.
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

from . import data
from .data import Book, User

REQUIRED = ("title", "author", "price", "category", "description")
LABELS = {
    "title": "title",
    "author": "author",
    "price": "price",
    "category": "category",
    "description": "description",
    "year": "year",
}
MAX_TITLE = 200
MAX_AUTHOR = 120
MAX_CATEGORY = 40
MAX_DESCRIPTION = 4000
MAX_PRICE = 10_000


class BookFormError(ValueError):
    """Field problems, as {field: message}. ``str()`` joins them for display."""

    def __init__(self, errors: dict[str, str]) -> None:
        self.errors = errors
        super().__init__(" ".join(errors.values()))


# --------------------------------------------------------------------------
# Checking a book's fields
# --------------------------------------------------------------------------
def _text(value) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def parse_price(value) -> float | None:
    """'$12.99', '12.99', 12.99 -> 12.99; anything else -> None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    match = re.fullmatch(r"\s*(?:US)?\$?\s*(\d{1,6}(?:\.\d{1,2})?)\s*(?:USD|dollars?)?\s*", str(value or ""), re.IGNORECASE)
    return float(match.group(1)) if match else None


def missing_fields(raw: dict) -> list[str]:
    """Required fields that are empty in ``raw`` (form values or the assistant's draft)."""
    return [key for key in REQUIRED if not _text(raw.get(key))]


def clean_book(raw: dict) -> dict:
    """Validated fields: title, author, price (float), category, description, year (int | None).

    Raises BookFormError listing every problem at once."""
    errors: dict[str, str] = {}
    title, author = _text(raw.get("title")), _text(raw.get("author"))
    category = _text(raw.get("category"))
    description = str(raw.get("description") or "").strip()

    if not title:
        errors["title"] = "Enter the title."
    elif len(title) > MAX_TITLE:
        errors["title"] = f"Keep the title under {MAX_TITLE} characters."
    if not author:
        errors["author"] = "Enter the author."
    elif len(author) > MAX_AUTHOR:
        errors["author"] = f"Keep the author under {MAX_AUTHOR} characters."

    price = parse_price(raw.get("price"))
    if not _text(raw.get("price")) and not isinstance(raw.get("price"), (int, float)):
        errors["price"] = "Enter the price."
    elif price is None or not 0 < price <= MAX_PRICE:
        errors["price"] = f"Enter a price above $0.00 and up to ${MAX_PRICE:,}, like 12.99."

    if not category:
        errors["category"] = "Choose a category."
    elif category.lower() == "all" or len(category) > MAX_CATEGORY:
        errors["category"] = f"Use a category name under {MAX_CATEGORY} characters (not “All”)."
    else:
        # Reuse an existing shelf's spelling: "fiction" -> "Fiction".
        category = next((c for c in data.CATEGORIES if c.lower() == category.lower()), category)

    if not description:
        errors["description"] = "Enter a description, or use Find online or Write with AI."
    elif len(description) > MAX_DESCRIPTION:
        errors["description"] = f"Keep the description under {MAX_DESCRIPTION:,} characters."

    year = None
    year_text = _text(raw.get("year"))
    if year_text:
        if not re.fullmatch(r"\d{1,4}", year_text) or not 0 < int(year_text) <= date.today().year + 1:
            errors["year"] = "Enter the year as a number, like 1965, or leave it blank."
        else:
            year = int(year_text)

    if errors:
        raise BookFormError(errors)
    return {
        "title": title,
        "author": author,
        "price": round(price, 2),
        "category": category,
        "description": description,
        "year": year,
    }


def find_duplicate(title: str, author: str) -> Book | None:
    """A catalogue book with the same title and author (ignoring case and spacing)."""
    key = (_text(title).lower(), _text(author).lower())
    return next((b for b in data.BOOKS if (_text(b.title).lower(), _text(b.author).lower()) == key), None)


# --------------------------------------------------------------------------
# Saving
# --------------------------------------------------------------------------
def _read(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    raw.setdefault("books", [])
    return raw


def _next_id(saved: list[dict]) -> int:
    used = {b.id for b in data.BOOKS} | {r["id"] for r in saved}
    return max([data.LOCAL_ID_START - 1, *(i for i in used if i >= data.LOCAL_ID_START)]) + 1


def add_book(user: User | None, raw: dict, path: Path | str | None = None) -> Book:
    """Check, save and publish a new book. Only an SU may do this.

    Raises PermissionError (not an SU), BookFormError (bad fields) or
    ValueError (the same title and author is already in the catalogue)."""
    if user is None or not user.can_manage_books:
        raise PermissionError("Only a super-user can add books.")
    fields = clean_book(raw)
    existing = find_duplicate(fields["title"], fields["author"])
    if existing is not None:
        raise ValueError(f"“{existing.title}” by {existing.author} is already in the catalogue.")

    path = Path(path) if path else data.USER_BOOKS_FILE
    saved = _read(path)
    book_id = _next_id(saved["books"])
    record = {
        "id": book_id,
        **{k: v for k, v in fields.items() if v is not None},
        "added_by": user.email,
        "added_on": date.today().isoformat(),
    }
    saved["books"].append(record)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(saved, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)  # atomic, like the account store

    book = data._book_from_record(record)
    data.register_book(book)
    return book


# --------------------------------------------------------------------------
# Help filling the form: Open Library and the local model
# --------------------------------------------------------------------------
def find_online(title: str, author: str = "") -> dict:
    """Description and first-published year from Open Library.

    Returns {"description": str, "year": int | None}. Raises LookupError with a
    message for the SU when nothing useful is found or the site can't be reached."""
    from . import openlibrary

    if not _text(title):
        raise LookupError("Enter the title (and ideally the author) first.")
    try:
        info = openlibrary.lookup(title, author)
    except openlibrary.OpenLibraryError as exc:
        raise LookupError("Couldn't reach Open Library. Check your internet connection and try again.") from exc
    if info is None:
        raise LookupError("No match on Open Library. Check the spelling, or write the description yourself.")
    if not info.description:
        raise LookupError("Open Library found the book but has no English description for it.")
    return {"description": info.description, "year": info.year}


def description_messages(title: str, author: str, category: str = "") -> list[dict]:
    """Chat messages asking the local model for a short shop description."""
    shelf = f" It goes on the {category} shelf." if _text(category) else ""
    return [
        {
            "role": "system",
            "content": (
                "You write short descriptions for a bookshop's catalogue. Write 2 to 4 plain sentences "
                "about what the book is about and who would enjoy it. No headings, no lists, no price, "
                "no quotation marks around the text. If you don't know the book, describe it only from "
                "its title, author and shelf, and don't invent plot details or awards."
            ),
        },
        {"role": "user", "content": f"Title: {_text(title)}\nAuthor: {_text(author)}.{shelf}"},
    ]


# --------------------------------------------------------------------------
# The Ask assistant (SU only): [[add_book: {...}]]
# --------------------------------------------------------------------------
_MARKER = re.compile(r"\[\[\s*add_book\s*:\s*(\{.*?\})\s*\]\]", re.IGNORECASE | re.DOTALL)
_OPEN_MARKER = re.compile(r"\[\[\s*add_book[^\]]*$", re.IGNORECASE | re.DOTALL)


def strip_markers(text: str, streaming: bool = False) -> str:
    text = _MARKER.sub("", text)
    if streaming:
        text = _OPEN_MARKER.sub("", text)
    return text.rstrip()


def extract_draft(text: str) -> dict | None:
    """The last add_book draft in a model reply, or None.

    A draft that isn't valid JSON comes back as {} so the app can still ask
    for the details again."""
    matches = _MARKER.findall(text)
    if not matches:
        return None
    try:
        draft = json.loads(matches[-1])
    except json.JSONDecodeError:
        return {}
    if not isinstance(draft, dict):
        return {}
    return {key: draft.get(key) for key in (*REQUIRED, "year") if draft.get(key) not in (None, "")}


def missing_message(missing: list[str]) -> str:
    names = [LABELS[k] for k in missing]
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + f" and {names[-1]}"
    return f"I still need the book's {listed} before I can fill in the Add book form. What should I use?"


BOOK_ACTION_RULES = [
    "",
    "Adding books (super-user only):",
    "The super-user can ask you to add a new book to the catalogue. Every book needs a title, an author,",
    "a price in US dollars, a category and a description. The year first published is optional.",
    "Use only details the super-user gave you or clearly agreed to. Never invent a title, an author or a price.",
    "If any required detail is missing, ask for exactly the missing ones and do not write the line below yet.",
    "You may draft the description yourself only if the super-user asks you to; show it to them first.",
    "Pick the category from this list when one fits, or use the one the super-user names: {categories}.",
    "When you have every required detail, finish your reply with one line exactly like",
    '[[add_book: {{"title": "...", "author": "...", "price": 12.99, "category": "...", "description": "...", "year": 1965}}]]',
    "(leave out year if you don't have it). The app then opens the Add book form filled in, and the",
    "super-user checks it and presses Add book. Do not say the book was added: it isn't until they press it.",
]


def book_action_rules() -> list[str]:
    categories = ", ".join(c for c in data.CATEGORIES if c != "All")
    return [line.format(categories=categories) for line in BOOK_ACTION_RULES]

