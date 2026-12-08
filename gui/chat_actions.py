"""Book suggestions and cart buttons for the Ask chat.

**The chat never changes the cart.** Only a click on an "Add to cart" button under a
reply does (see :class:`gui.pages.chat.Bubble`). This module decides *which* books to
offer a button for, from three sources, always checked against the real catalogue:

1. **Model suggestions**: the system prompt (see :mod:`gui.llm`) tells the model to
   finish a reply with ``[[suggest: 84]]`` (a catalogue id or exact title) for each
   catalogue book it recommends or answers about. The marker is stripped from what the
   customer sees and from the history. The old ``[[add_to_cart: 84]]`` spelling is still
   understood, but only as a suggestion: it never touches the cart.
2. **Title fallback**: if the model forgot the marker, books whose exact title appears in
   the reply are offered instead (see :func:`titles_in_text`).
3. **Explicit requests** such as "add The Quiet Orchard to my cart" are recognised in the
   user's own message; the app shows that book with a button instead of adding it.

Nothing here depends on Qt, so it is easy to test.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from . import data
from .data import Book

MAX_BUTTONS = 3  # "Add to cart" buttons under one reply
MAX_ADDS_PER_REPLY = 5  # titles parsed from one "add A, B and C to my cart" message

_MARKER = re.compile(r"\[\[\s*(?:suggest|add_to_cart)\s*:\s*([^\]\n]{1,120}?)\s*\]\]", re.IGNORECASE)
_OPEN_MARKER = re.compile(r"\[\[[^\]]*$")  # a marker still being streamed

# "add X to my cart", "put X in the basket", "please add X to cart"
_ADD = re.compile(
    r"\b(?:add|put|place|throw|drop|stick)\s+(?P<what>.+?)\s+"
    r"(?:to|in|into|on)\s+(?:(?:my|the|your)\s+)?(?:shopping\s+)?(?:cart|basket)\b",
    re.IGNORECASE,
)
_GENERIC = {"a book", "book", "books", "some books", "a novel", "novel", "something", "anything", "a title", "any book", "a few books", "some book", "a good book"}
_QUESTION = re.compile(r"(?:can|could|would|will|does|do|is|are|how|what|why|which|who|where|when|should)\b", re.IGNORECASE)
_PRONOUNS = {
    "it", "this", "that", "these", "those", "them", "one", "both", "all", "everything",
    "the first", "the second", "the third", "the last", "the first one", "the second one",
    "the third one", "the last one", "that one", "this one", "the book", "that book", "this book",
}
# Phrases a model uses when it claims it changed the cart.
_CART_CLAIM = re.compile(
    r"\b(?:added|adding|i'll add|i will add|let me add|i can add|i've put|putting|placed)\b[^.!?\n]{0,80}\b(?:cart|basket)\b",
    re.IGNORECASE,
)

NOT_ADDED_NOTE = "Nothing is added to your cart until you tap **Add to cart** on a book."
TAP_HINT = "Tap **Add to cart** below to add it."

_SENTENCE = re.compile(r"[^.!?\n]*[.!?]*\s*")


# --------------------------------------------------------------------------
# Markers in model replies
# --------------------------------------------------------------------------
def strip_markers(text: str, streaming: bool = False) -> str:
    """``text`` without ``[[suggest: …]]`` lines. While streaming, also hide a half-written one."""
    text = _MARKER.sub("", text)
    if streaming:
        text = _OPEN_MARKER.sub("", text)
    return text.rstrip()


def extract_suggestions(text: str) -> list[str]:
    """The ids or titles the model marked, in order, without duplicates."""
    seen: list[str] = []
    for match in _MARKER.finditer(text):
        arg = match.group(1).strip().strip("\"'“”")
        if arg and arg.lower() not in (s.lower() for s in seen):
            seen.append(arg)
    return seen


def claims_cart_change(text: str) -> bool:
    return bool(_CART_CLAIM.search(text))


def remove_cart_claims(text: str) -> tuple[str, bool]:
    """``text`` without sentences that claim the cart was changed, and whether any were removed."""
    kept: list[str] = []
    removed = False
    for sentence in _SENTENCE.findall(text):
        if sentence and claims_cart_change(sentence):
            removed = True
        else:
            kept.append(sentence)
    return "".join(kept).strip(), removed


def suggested_books(raw: str, books: Iterable[Book] | None = None) -> list[Book]:
    """Catalogue books to offer a button for in a model reply (at most :data:`MAX_BUTTONS`).

    Valid markers win; unknown ids and ambiguous titles are ignored. With no valid marker,
    fall back to exact titles mentioned in the reply."""
    catalog = list(data.BOOKS if books is None else books)
    found: list[Book] = []
    for arg in extract_suggestions(raw):
        match = resolve_marker_arg(arg, catalog)
        if len(match) == 1 and match[0].id not in {b.id for b in found}:
            found.append(match[0])
    if not found:
        found = titles_in_text(strip_markers(raw), catalog)
    return found[:MAX_BUTTONS]


def titles_in_text(text: str, books: Iterable[Book]) -> list[Book]:
    """Books whose full title (or main title before ';'/':') appears as whole words in ``text``.

    Titles shorter than 5 characters are skipped to avoid false positives."""
    haystack = f" {_norm_keep_the(text)} "
    hits: list[tuple[int, Book]] = []
    for book in books:
        for name in {_norm_keep_the(book.title), _norm_keep_the(re.split(r";|:| or, ", book.title, maxsplit=1, flags=re.IGNORECASE)[0])}:
            if len(name) >= 5 and (pos := haystack.find(f" {name} ")) >= 0:
                hits.append((pos, book))
                break
    hits.sort(key=lambda h: h[0])
    return [b for _pos, b in hits]


# --------------------------------------------------------------------------
# Finding the book someone means
# --------------------------------------------------------------------------
_PUNCT = re.compile(r"[^\w\s]", re.UNICODE)
_FILLER = re.compile(r"^(?:(?:a|an|the)\s+)?(?:(?:copy|copies)\s+of\s+)?(?:(?:a|an|the)\s+)?(?:book\s+)?(?:called\s+|titled\s+|named\s+)?", re.IGNORECASE)
_LEADING_ARTICLE = re.compile(r"^(?:the|a|an)\s+")


def _norm_keep_the(text: str) -> str:
    return " ".join(_PUNCT.sub(" ", text.lower()).split())


def _norm(text: str) -> str:
    text = _PUNCT.sub(" ", text.lower())
    return _LEADING_ARTICLE.sub("", " ".join(text.split()))


def _main_title(title: str) -> str:
    """'Frankenstein; Or, The Modern Prometheus' -> 'frankenstein'."""
    return _norm(re.split(r";|:| or, | or ", title, maxsplit=1, flags=re.IGNORECASE)[0])


def _lookup(query: str, catalog: list[Book], search: Callable[[str], list[Book]]) -> tuple[int, list[Book]]:
    """(quality, books): 3 = exact title, 2 = title contained in the words, 1 = search hit, 0 = none."""
    cleaned = _FILLER.sub("", query.strip().strip("\"'“”.!?"))
    q = _norm(cleaned)
    if len(q) < 2:
        return 0, []

    exact = [b for b in catalog if q in (_norm(b.title), _main_title(b.title))]
    if exact:
        return 3, exact[:1]

    contained = [
        b for b in catalog
        if (len(q) >= 4 and q in _norm(b.title))
        or (len(_main_title(b.title)) >= 4 and _main_title(b.title) in q)
    ]
    if contained:
        return 2, contained[:3]

    ids = {b.id for b in catalog}
    try:
        hits = [b for b in search(cleaned) if b.id in ids]
    except Exception:  # noqa: BLE001 - a search hiccup must not break chat
        hits = []
    return (1, hits[:3]) if hits else (0, [])


def find_books(query: str, books: Iterable[Book] | None = None, search: Callable[[str], list[Book]] | None = None) -> list[Book]:
    """Books that could be what ``query`` names: one means a clear match, several mean ambiguous."""
    catalog = list(data.BOOKS if books is None else books)
    return _lookup(query, catalog, data.search if search is None else search)[1]


def resolve_marker_arg(arg: str, books: Iterable[Book] | None = None) -> list[Book]:
    """A model-supplied id ('84') or title; like :func:`find_books`."""
    arg = arg.strip()
    if arg.isdigit():
        book = data.book_by_id(int(arg))
        return [book] if book is not None else []
    return find_books(arg, books)


# --------------------------------------------------------------------------
# Explicit requests typed by the user
# --------------------------------------------------------------------------
@dataclass
class AddRequest:
    """One thing the user asked to add: what they typed and the books it could mean."""

    text: str
    books: list[Book] = field(default_factory=list)


def explicit_add_request(message: str, books: Iterable[Book] | None = None) -> list[AddRequest] | None:
    """Parse "add <title(s)> to my cart"; ``None`` if the message isn't that, or is vague ("add it")."""
    match = _ADD.search(message)
    if match is None:
        return None
    what = match.group("what").strip().strip("\"'“”,. ")
    if not what or what.lower() in _PRONOUNS or what.lower() in _GENERIC:
        return None
    catalog = list(data.BOOKS if books is None else books)
    requests = _parse_what(what, catalog)
    # "Can the assistant add a book to my cart?" names no book: it is a question, not a request.
    if _QUESTION.match(message.strip()) and not any(r.books for r in requests):
        return None
    return requests


def _parse_what(what: str, catalog: list[Book]) -> list[AddRequest]:

    whole = find_books(what, catalog)
    if len(whole) == 1:
        return [AddRequest(what, whole)]

    segments = _split_titles(what, catalog)
    if segments is not None:
        seen: set[int] = set()
        requests: list[AddRequest] = []
        for text, found in segments:
            if len(found) == 1 and found[0].id in seen:
                continue
            seen.update(b.id for b in found if len(found) == 1)
            requests.append(AddRequest(text, found))
        return requests[:MAX_ADDS_PER_REPLY]
    return [AddRequest(what, whole)]


_WEIGHT = {0: 0, 1: 1, 2: 1, 3: 10}  # an exact title is worth far more than a partial hit


def _split_titles(what: str, catalog: list[Book]) -> list[tuple[str, list[Book]]] | None:
    """Split "A, B and C" into titles, even when a title contains "and" ("Pride and Prejudice").

    Tries every way of cutting at the commas, "&" and "and" words and keeps the one whose
    pieces are the best title matches (an exact title beats a partial one).
    """
    pieces = re.split(r"(\s*(?:,|&|\band\b)\s*)", what)
    n = len(pieces) // 2 + 1
    if n < 2 or n > 8:
        return None
    search = data.search

    cache: dict[tuple[int, int], tuple[int, list[Book]]] = {}

    def score(i: int, j: int) -> tuple[int, list[Book], str]:
        text = "".join(pieces[2 * i : 2 * j + 1]).strip().strip("\"'“”,. ")
        if (i, j) not in cache:
            cache[(i, j)] = _lookup(text, catalog, search)
        quality, found = cache[(i, j)]
        return (_WEIGHT[quality] if len(found) == 1 else 0), found, text

    best: list[tuple[int, int] | None] = [None] * (n + 1)  # (total score, start of last piece)
    best[0] = (0, 0)
    for end in range(1, n + 1):
        for start in range(end):
            if best[start] is None:
                continue
            quality, _found, _text = score(start, end - 1)
            if quality == 0:
                continue
            total = best[start][0] + quality
            if best[end] is None or total > best[end][0]:
                best[end] = (total, start)
    if best[n] is None:
        return None
    out: list[tuple[str, list[Book]]] = []
    end = n
    while end > 0:
        start = best[end][1]
        _quality, found, text = score(start, end - 1)
        out.append((text, found))
        end = start
    return out[::-1]


# --------------------------------------------------------------------------
# What to show for an explicit request (the app never adds anything itself)
# --------------------------------------------------------------------------
SU_REFUSAL = "Super-users don't shop, so there is no cart to add books to. Sign in with a customer account to buy."
FOUND_LINE = "Here it is. Tap **Add to cart** to add it."
FOUND_MANY_LINE = "Here they are. Tap **Add to cart** on each one you want."


def _not_found_line(request: AddRequest) -> str:
    if not request.books:
        return f"I couldn't find a book called “{request.text}” in the store."
    options = "; ".join(f"*{b.title}* by {b.author}" for b in request.books)
    return f"“{request.text}” could mean more than one book: {options}. Tap **Add to cart** on the one you want."


def _cannot_shop(session) -> bool:
    return not getattr(session, "can_shop", True)


def offer_requests(session, requests: list[AddRequest]) -> tuple[str, list[Book]]:
    """Reply text and the books to show buttons for. The cart is never touched."""
    if _cannot_shop(session):
        return SU_REFUSAL, []
    exact: list[Book] = []
    options: list[Book] = []
    lines: list[str] = []
    for request in requests:
        if len(request.books) == 1:
            if request.books[0].id not in {b.id for b in exact}:
                exact.append(request.books[0])
        else:
            lines.append(_not_found_line(request))
            options += [b for b in request.books if b.id not in {o.id for o in options}]
    if exact:
        lines.insert(0, FOUND_LINE if len(exact) == 1 and not options else FOUND_MANY_LINE)
    return "\n\n".join(lines), (exact + options)[:MAX_BUTTONS]
