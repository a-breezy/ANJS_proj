"""Local-document retrieval for the Ask chat (RAG).

Before the chat asks the language model, it checks the question against the
store's own documents in ``docs/`` (store hours, policies, membership, team,
FAQ, and for super-users the ``docs/su/`` playbooks).

* Every ``*.md`` file is split at its ``##`` headings into short chunks and put
  in an in-memory SQLite FTS5 table (the same idea as :mod:`gui.search`).
  Nothing outside ``docs/`` is ever read.
* A question is turned into its content words (stop-words dropped) and matched
  with OR; chunks are ranked with BM25 (a heading hit counts most), scaled by the
  share of the question's words the chunk contains.
* The question is "about the local documents" when the best chunk scores at
  least :func:`min_score` (default 3.0, override with ``ANJS_RAG_MIN_SCORE``).
  The default was calibrated on ``tests/rag_questions.json``.
* ``docs/su/`` is only searched for a super-user; other roles never get a
  chunk from it.
* The label ("Answered via RAG ...") is added by the app, never by the model.

No Qt and no network here, so it is easy to test.
"""
from __future__ import annotations

import os
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from . import reports
from .config import PROJECT

DOCS_DIR = PROJECT / "docs"
SU_FOLDER = "su"
DEFAULT_MIN_SCORE = 3.0
TOP_K = 3
KEEP_RATIO = 0.4  # a chunk must also score at least this share of the best one
MAX_CHUNK_WORDS = 200
WEIGHTS = (12.0, 3.0, 1.0)  # bm25 column weights: heading, document title, text

LLM_LABEL = "Answered by the LLM (no local document matched)"

_WORD = re.compile(r"[a-z0-9]+")
_STOP = set("""
a about above after again all am an and any are aren't as at be because been before being below between both
but by can can't cannot could couldn't did do does doesn't doing don't down during each few for from further
get got had has have having he her here hers him his how i i'd i'll i'm i've if in into is isn't it it's its
just let like me more most my myself no nor not of off on once only or other our ours out over own same she
should so some such than that the their theirs them then there these they this those through to too under
until up us very want was we were what what's when where which while who whom why will with would you your
yours tell please give need know explain find show help
bookstore store sonder app tab page
write wrote written make made first one also many
something anything everything someone recommend recommendation suggest suggestion love loved really good great read reading next grab
s t d ll re ve
""".split())


def _terms(question: str) -> list[str]:
    seen: list[str] = []
    for word in _WORD.findall(question.lower().replace("'", "")):
        if word not in _STOP and (len(word) > 1 or word.isdigit()) and word not in seen:
            seen.append(word)
    return seen


def min_score() -> float:
    """The relevance threshold (``ANJS_RAG_MIN_SCORE``, read on every call)."""
    try:
        return float(os.environ.get("ANJS_RAG_MIN_SCORE", DEFAULT_MIN_SCORE))
    except ValueError:
        return DEFAULT_MIN_SCORE


@dataclass(frozen=True)
class Chunk:
    source: str   # file path inside docs/, e.g. "faq.md" or "su/adding_books.md"
    heading: str
    text: str
    score: float = 0.0
    su_only: bool = False


def chunk_markdown(source: str, markdown: str, su_only: bool = False) -> tuple[list[Chunk], str]:
    """Split one document at its ``##`` headings (long sections split again at paragraphs).
    Returns the chunks and the document's ``#`` title."""
    title = ""
    heading = ""
    body: list[str] = []
    sections: list[tuple[str, str]] = []

    def flush() -> None:
        text = "\n".join(body).strip()
        if text:
            sections.append((heading, text))
        body.clear()

    for line in markdown.splitlines():
        if line.startswith("# ") and not title:
            title = line[2:].strip()
        elif line.startswith("## "):
            flush()
            heading = line[3:].strip()
        else:
            body.append(line)
    flush()

    chunks = []
    for head, text in sections:
        parts, current = [], []
        for paragraph in re.split(r"\n\s*\n", text):
            if current and len(" ".join(current + [paragraph]).split()) > MAX_CHUNK_WORDS:
                parts.append("\n\n".join(current))
                current = []
            current.append(paragraph.strip())
        parts.append("\n\n".join(current))
        chunks += [Chunk(source, head or title, p, 0.0, su_only) for p in parts if p.strip()]
    return chunks, title


class DocIndex:
    """All chunks of every ``*.md`` under ``docs_dir``, searchable. An empty or missing folder gives an empty index."""

    def __init__(self, docs_dir: Path | str | None = None) -> None:
        self.docs_dir = Path(docs_dir) if docs_dir is not None else DOCS_DIR
        self._chunks: dict[int, Chunk] = {}
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.execute(
            "CREATE VIRTUAL TABLE docs USING fts5(heading, title, text, tokenize='porter unicode61 remove_diacritics 2')"
        )
        self._load()

    def _load(self) -> None:
        try:
            files = sorted(p for p in self.docs_dir.rglob("*.md") if p.is_file())
        except OSError:
            return
        rowid = 0
        for path in files:
            relative = path.relative_to(self.docs_dir)
            if len(relative.parts) > 2 or any(part.startswith(".") for part in relative.parts):
                continue
            try:
                markdown = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            su_only = relative.parts[0] == SU_FOLDER
            chunks, title = chunk_markdown(relative.as_posix(), markdown, su_only)
            for chunk in chunks:
                rowid += 1
                self._chunks[rowid] = chunk
                self._db.execute(
                    "INSERT INTO docs (rowid, heading, title, text) VALUES (?, ?, ?, ?)",
                    (rowid, chunk.heading, title, chunk.text),
                )

    def __len__(self) -> int:
        return len(self._chunks)

    def chunks(self, include_su: bool = True) -> list[Chunk]:
        return [c for c in self._chunks.values() if include_su or not c.su_only]

    def search(self, question: str, include_su: bool = False, limit: int = 10) -> list[Chunk]:
        """Best chunks first, each with its score (higher is better). No threshold is applied here."""
        terms = _terms(question)
        if not terms or not self._chunks:
            return []
        expression = " OR ".join(f'"{t}"' for t in terms)
        rows = self._db.execute(
            f"SELECT rowid, -bm25(docs, {', '.join(map(str, WEIGHTS))}) FROM docs WHERE docs MATCH ? "
            "ORDER BY 2 DESC LIMIT 60",
            (expression,),
        ).fetchall()
        # Coverage: a chunk that matches only one of several words in the question (a stray
        # "states" in "United States") counts for less than one that matches most of them.
        matched: dict[int, int] = {}
        for term in terms:
            for (rowid,) in self._db.execute("SELECT rowid FROM docs WHERE docs MATCH ?", (f'"{term}"',)):
                matched[rowid] = matched.get(rowid, 0) + 1
        found = []
        for rowid, score in rows:
            chunk = self._chunks[rowid]
            if chunk.su_only and not include_su:
                continue
            coverage = matched.get(rowid, 1) / len(terms)
            found.append(Chunk(chunk.source, chunk.heading, chunk.text, round(score * coverage, 3), chunk.su_only))
        found.sort(key=lambda c: -c.score)
        return found[:limit]

    def close(self) -> None:
        self._db.close()


_index: DocIndex | None = None


def doc_index() -> DocIndex:
    global _index
    if _index is None:
        _index = DocIndex()
    return _index


def reset_index() -> None:
    """Forget the index so the next question re-reads ``docs/``."""
    global _index
    if _index is not None:
        _index.close()
    _index = None


def best_score(question: str, include_su: bool = False, index: DocIndex | None = None) -> float:
    found = (index if index is not None else doc_index()).search(question, include_su, 1)
    return found[0].score if found else 0.0


def retrieve(question: str, include_su: bool = False, k: int = TOP_K,
             threshold: float | None = None, index: DocIndex | None = None) -> list[Chunk]:
    """The chunks to answer ``question`` from, or [] when no local document is relevant.

    ``include_su`` must come from :func:`can_see_su_docs`, never from the UI role."""
    threshold = min_score() if threshold is None else threshold
    found = (index if index is not None else doc_index()).search(question, include_su, k * 3)
    if not found or found[0].score < threshold:
        return []
    floor = max(threshold, found[0].score * KEEP_RATIO)
    return [c for c in found if c.score >= floor][:k]


PLAYBOOK = "su/ai_suggestions.md"


def playbook_chunks(query: str, k: int = 4, index: DocIndex | None = None) -> list[Chunk]:
    """Parts of the revenue playbook (``docs/su/ai_suggestions.md``) that fit ``query``, best first.

    Used to ground the Financials "Generate AI insights" prompt. The playbook is super-user
    material: only call this for a verified SU (``financials.ai_report`` checks that)."""
    index = index if index is not None else doc_index()
    own = [c for c in index.search(query, include_su=True, limit=50) if c.source == PLAYBOOK]
    intro = [c for c in index.chunks() if c.source == PLAYBOOK][:1]
    picked = own[:k]
    return [c for c in intro if c not in picked][:1] + picked


def can_see_su_docs(store, user) -> bool:
    """True only for a signed-in, active super-user, checked against the store (not the session's copy)."""
    if user is None or getattr(user, "is_visitor", True):
        return False
    try:
        record = store.get_user(user.email)
    except Exception:  # noqa: BLE001 - a store hiccup must never widen access
        return False
    return bool(record) and record.get("role") == "SU" and not record.get("suspended", False)


# --------------------------------------------------------------------------
# Labels and answers (added by the app, never by the model)
# --------------------------------------------------------------------------
def sources(hits: list[Chunk]) -> list[str]:
    return list(dict.fromkeys(c.source for c in hits))


def label(hits: list[Chunk]) -> str:
    """``Answered via RAG · source: faq.md, policies.md`` or the LLM label when there are no hits."""
    if not hits:
        return LLM_LABEL
    return "Answered via RAG · source: " + ", ".join(sources(hits))


def passage(hits: list[Chunk]) -> str:
    """The best matching passage as written, for when the model can't be reached."""
    best = hits[0]
    return f"**{best.heading}**\n\n{best.text}" if best.heading else best.text


# --------------------------------------------------------------------------
# Which questions skip RAG
# --------------------------------------------------------------------------
# Action requests must reach the model (or the cart code) with the role's action rules,
# even when their words also appear in a document: "add Dune by Frank Herbert, $12.99 ..."
# matches adding_books.md, but the SU wants a draft, not a help page.
_POLITE = r"(?:(?:please|pls|ok(?:ay)?|hey|so|now|and|then)[ ,]+)*(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|i(?:'d| would| want| need| wish)(?:\s+like)?\s+to\s+|i(?:'d| would)\s+like\s+to\s+|let'?s\s+|i(?:'m| am)\s+going\s+to\s+)?"
_ADD_REQUEST = re.compile(rf"^\s*{_POLITE}(?:add|put|place|throw|drop|stick|create|register)\b", re.IGNORECASE)
_CART_WORDS = re.compile(r"\b(?:cart|basket)\b", re.IGNORECASE)
_QUESTION_START = re.compile(
    r"^\s*(?:(?:please|ok(?:ay)?|hey|so|and)[ ,]+)*"
    r"(?:how|what|whats|where|when|why|who|which|is|are|does|do|did|am|can i|can we|could i|should i|will i|may i)\b",
    re.IGNORECASE,
)


def is_action_request(text: str, in_book_flow: bool = False) -> bool:
    """True for a request to *do* something (add to cart, add a book) rather than a question about the store.

    ``in_book_flow``: the super-user is part-way through giving the assistant a book's details,
    so a plain statement is probably an answer to the assistant's question."""
    if _QUESTION_START.match(text):
        return False
    if _ADD_REQUEST.match(text):
        return True
    if in_book_flow and not text.rstrip().endswith("?"):
        return True
    return False


# --------------------------------------------------------------------------
# Prompt for the model
# --------------------------------------------------------------------------
MAX_HISTORY = 6


def build_messages(hits: list[Chunk], history: list[dict], report: dict | None = None) -> list[dict]:
    """Chat messages that make the model write the answer from ``hits`` only.

    The instruction goes last in the system message because small models weigh it more there.
    ``report`` (the live financial report) is only passed for a super-user asking about a playbook."""
    lines = ["Context from the store's own documents:"]
    for chunk in hits:
        lines += ["", f"[{chunk.source}] {chunk.heading}", chunk.text]
    if report is not None:
        import json

        lines += ["", "Live bookstore report (exact figures, may be used for the answer):",
                  json.dumps(reports.prompt_report(report), separators=(",", ":"))]
    lines += [
        "",
        "Answer the user's question using ONLY the context above. Be brief and plain.",
        "If the context does not contain the answer, say you could not find it in the store documents.",
        "Do not invent facts, prices or policies. Do not write 'Answered via RAG' or name your sources:",
        "the app adds that line itself. Do not write any [[...]] action lines.",
    ]
    return [{"role": "system", "content": "\n".join(lines)}, *history[-MAX_HISTORY:]]
