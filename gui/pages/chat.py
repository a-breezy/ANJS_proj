"""Ask tab: chat with a locally hosted LLM to work out what to read next.

Replies stream in from Ollama (see :mod:`gui.llm`) on a background thread so
the window stays responsive. The model is told about the catalog and, when
someone is signed in, the books they have already bought. It can also add
books, but it never changes the cart: under a reply that suggests catalogue books the
chat shows "Add to cart" buttons (see :mod:`gui.chat_actions`) and only a click adds one.
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..data import Book

from .. import catalog_admin, chat_actions, data, llm, rag, speech
from ..session import Session
from ..widgets import Page, make_button, make_label, scroll_column

SUGGESTIONS = [
    "Something cozy for a rainy weekend",
    "I loved a book about systems thinking. What next?",
    "Help me pick a textbook for discrete math",
]
GREETING ="Tell me what you've enjoyed lately, or what you're in the mood for, and I'll suggest a book."


class _Bridge(QObject):
    """Carries results from the worker thread back to the GUI thread."""

    chunk = Signal(int, str)
    failed = Signal(int, str)
    done = Signal(int)


class _VoiceBridge(QObject):
    """Carries speech results from the worker thread back to the GUI thread."""

    status = Signal(int, str)
    text = Signal(int, str)
    failed = Signal(int, str)


def _emit(signal, *args) -> None:
    try:
        signal.emit(*args)
    except RuntimeError:  # the page was closed while the model was replying
        pass


def _stream(bridge: _Bridge, request_id: int, messages: list[dict], prefs: dict | None = None) -> None:
    try:
        for piece in llm.stream_chat(messages, prefs=prefs):
            _emit(bridge.chunk, request_id, piece)
    except llm.LLMError as exc:
        _emit(bridge.failed, request_id, str(exc))
    except Exception as exc:  # noqa: BLE001 - surface anything else in the chat too
        _emit(bridge.failed, request_id, f"Something went wrong talking to the model: {exc}")
    else:
        _emit(bridge.done, request_id)


def _transcribe(bridge: _VoiceBridge, voice_id: int, audio) -> None:
    """Worker thread: load the model (telling the user on first use), then transcribe."""
    try:
        if not speech.model_loaded():
            if speech.model_downloaded():
                _emit(bridge.status, voice_id, "Loading the speech model…")
            else:
                _emit(
                    bridge.status,
                    voice_id,
                    f"Downloading the speech model ({speech.model_size_text()}). This happens once and needs "
                    "an internet connection…",
                )
            speech.load_model()
        _emit(bridge.status, voice_id, "Transcribing…")
        _emit(bridge.text, voice_id, speech.transcribe(audio))
    except speech.SpeechError as exc:
        _emit(bridge.failed, voice_id, str(exc))
    except Exception as exc:  # noqa: BLE001
        _emit(bridge.failed, voice_id, f"Voice input failed: {exc}")


def _short(title: str, limit: int = 34) -> str:
    return title if len(title) <= limit else title[: limit - 1].rstrip() + "…"


class Bubble(QWidget):
    """One chat message, right-aligned for the user and left-aligned for the bot.

    A bot reply can carry a small ``caption`` above its text (how it was answered, see
    :mod:`gui.rag`). The caption is part of the bubble, never part of the message text."""

    view_book = Signal(object)

    def __init__(self, text: str, role: str, caption: str = "") -> None:
        super().__init__()
        self._session: Session | None = None
        self._buttons: list[tuple[Book, QPushButton]] = []
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)
        self.caption = QLabel()
        self.caption.setProperty("role", "bubble_caption")
        self.caption.setWordWrap(True)
        self.caption.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.set_caption(caption)
        outer.addWidget(self.caption)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(row)
        self.label = QLabel()
        self.label.setProperty("role", f"bubble_{role}")
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.label.setTextFormat(Qt.TextFormat.MarkdownText if role == "bot" else Qt.TextFormat.PlainText)
        self.set_text(text)
        self._offers = QVBoxLayout()
        self._offers.setContentsMargins(0, 0, 0, 0)
        self._offers.setSpacing(6)
        outer.addLayout(self._offers)
        if role == "user":
            row.addStretch(1)
            row.addWidget(self.label, 3)
        else:
            row.addWidget(self.label, 3)
            row.addStretch(1)

    def set_text(self, text: str) -> None:
        self.label.setText(text)

    def set_books(self, session: Session, books: list[Book]) -> None:
        """Offer an "Add to cart" button per book. Only a click changes the cart."""
        self._session = session
        self._buttons = []
        for book in books:
            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(8)
            add = make_button("", "cart", height=34)
            add.setToolTip(f"{book.title} by {book.author}")
            add.clicked.connect(lambda _=False, b=book: self._add(b))
            line.addWidget(add)
            view = make_button("View book", "link", height=34)
            view.clicked.connect(lambda _=False, b=book: self.view_book.emit(b))
            line.addWidget(view)
            line.addStretch(1)
            self._offers.addLayout(line)
            self._buttons.append((book, add))
        session.cart_changed.connect(self._refresh_buttons)
        self._refresh_buttons()

    def _add(self, book: Book) -> None:
        if self._session is None or any(b.id == book.id for b in self._session.cart):
            return
        try:
            self._session.add_to_cart(book)
        except PermissionError:
            pass
        self._refresh_buttons()

    def _refresh_buttons(self) -> None:
        if self._session is None:
            return
        in_cart = {b.id for b in self._session.cart}
        for book, button in self._buttons:
            done = book.id in in_cart
            button.setText(f"In cart ✓ · {_short(book.title)}" if done else f"Add to cart · {_short(book.title)} · {book.price_text}")
            button.setEnabled(not done)

    def set_caption(self, caption: str) -> None:
        self.caption.setText(caption)
        self.caption.setVisible(bool(caption))


def _strip_all(text: str, streaming: bool = False) -> str:
    """The reply without any action lines (cart or add-book), as the user should see it."""
    return catalog_admin.strip_markers(chat_actions.strip_markers(text, streaming), streaming)


class ChatPage(Page):
    book_draft_ready = Signal(dict)  # SU only: the assistant has every detail for Add book
    book_requested = Signal(object)  # "View book" under a suggestion

    def __init__(self, session: Session) -> None:
        super().__init__()
        self.session = session
        self._history: list[dict] = []  # {"role": "user"|"assistant", "content": str}
        self._request_id = 0
        self._pending: Bubble | None = None
        self._reply = ""
        self._hits: list[rag.Chunk] = []  # the document chunks the pending reply is built from ([] = LLM)
        self._book_flow = False  # an SU is giving the assistant a new book's details
        self._bridge = _Bridge(self)
        self._bridge.chunk.connect(self._on_chunk)
        self._bridge.failed.connect(self._on_failed)
        self._bridge.done.connect(self._on_done)
        self._voice_state = "idle"  # idle -> recording -> transcribing -> idle
        self._voice_id = 0
        self._recorder: speech.Recorder | None = None
        self._voice_bridge = _VoiceBridge(self)
        self._voice_bridge.status.connect(self._on_voice_status)
        self._voice_bridge.text.connect(self._on_voice_text)
        self._voice_bridge.failed.connect(self._on_voice_failed)
        self._voice_timer = QTimer(self)  # stops the recording at the length cap
        self._voice_timer.setInterval(250)
        self._voice_timer.timeout.connect(self._check_voice_limit)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll, col = scroll_column(max_width=820)
        outer.addWidget(self.scroll, 1)
        header = QHBoxLayout()
        title = QVBoxLayout()
        title.setSpacing(0)
        title.addWidget(make_label("Ask the bookseller", "h2"))
        title.addWidget(make_label(f"Runs on your computer with {llm.MODEL} (Ollama)", "muted", wrap=True))
        header.addLayout(title, 1)
        self.new_chat = make_button("New chat", "small", height=34)
        self.new_chat.clicked.connect(self.reset)
        header.addWidget(self.new_chat, 0, Qt.AlignmentFlag.AlignTop)
        col.addLayout(header)

        self.messages = QVBoxLayout()
        self.messages.setSpacing(10)
        col.addLayout(self.messages)

        self.suggestions = QWidget()
        sugg = QVBoxLayout(self.suggestions)
        sugg.setContentsMargins(0, 0, 0, 0)
        sugg.setSpacing(8)
        for text in SUGGESTIONS:
            chip = make_button(text, "chip", height=38)
            chip.clicked.connect(lambda _=False, t=text: self.send(t))
            sugg.addWidget(chip, 0, Qt.AlignmentFlag.AlignLeft)
        col.addWidget(self.suggestions)
        col.addStretch()

        # Input row, pinned below the conversation
        composer = QWidget()
        composer_col = QVBoxLayout(composer)
        composer_col.setContentsMargins(16, 8, 16, 12)
        composer_col.setSpacing(6)
        self.voice_status = make_label("", "voice_status", wrap=True)
        self.voice_status.hide()
        composer_col.addWidget(self.voice_status)
        row = QHBoxLayout()
        row.setSpacing(8)
        composer_col.addLayout(row)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask for a recommendation…")
        self.input.setFixedHeight(48)
        self.input.returnPressed.connect(self._send_input)
        row.addWidget(self.input, 1)
        self.mic_btn = make_button("", "mic", height=48, icon="mic", token="outline")
        self.mic_btn.setFixedWidth(48)
        self.mic_btn.setIconSize(QSize(26, 26))
        self.mic_btn.clicked.connect(self._toggle_voice)
        row.addWidget(self.mic_btn)
        self._set_voice_state("idle")
        self.send_btn = make_button("Send", "primary", height=48)
        self.send_btn.clicked.connect(self._send_input)
        row.addWidget(self.send_btn)
        outer.addWidget(composer)

        self.reset()

    # --- public -----------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self._pending is not None

    def reset(self) -> None:
        """Start a new conversation (any reply still streaming is ignored)."""
        self._request_id += 1
        self.stop_voice()
        self._pending = None
        self._hits = []
        self._book_flow = False
        self._history.clear()
        while self.messages.count():
            widget = self.messages.takeAt(0).widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.messages.addWidget(Bubble(GREETING, "bot"))
        self.suggestions.show()
        self._set_busy(False)

    def send(self, text: str) -> None:
        text = text.strip()
        if not text or self.busy:
            return


        self.suggestions.hide()
        self._history.append({"role": "user", "content": text})
        self.messages.addWidget(Bubble(text, "user"))

        # "add <title> to my cart": show the book with an Add to cart button; the click is the user's.
        requests = chat_actions.explicit_add_request(text, data.BOOKS)
        if requests is not None:
            reply, books = chat_actions.offer_requests(self.session, requests)
            self._reply_locally(reply, books)
            return

        self._pending = Bubble("Thinking…", "bot")
        self._reply = ""
        self._hits = []
        self.messages.addWidget(self._pending)
        self._set_busy(True)
        self._scroll_to_end()

        role = self.session.user.role if self.session.user else "VS"
        report = (
            self.session.store.financial_summary()
            if role == "SU"
            else None
        )

        answer = llm.financial_answer(text, role, report)

        if answer is not None:
            self._on_chunk(self._request_id, answer)
            self._on_done(self._request_id)
            return

        # Local documents first (see gui.rag). Requests to do something (add a
        # book) skip this and go to the model, which has the role's action rules.
        self._hits = self._document_hits(text)
        self._pending.set_caption(rag.label(self._hits))
        prefs = self._prefs()
        if self._hits:
            use_report = report if any(c.su_only for c in self._hits) else None
            messages = rag.build_messages(self._hits, self._history, use_report)
            prefs = {"creativity": "focused"}  # stick to the documents
        else:
            purchased = (
                [book for book, _order in self.session.purchases]
                if role in ("RC", "VC")
                else []
            )
            messages = [
                {
                    "role": "system",
                    "content": llm.system_prompt(
                        data.BOOKS,
                        purchased,
                        role=role,
                        orders=self.session.orders if role in ("RC", "VC") else (),
                        query=text,
                        prefs=prefs,
                        financial_summary=report,
                    ),
                },
                *self._history[-llm.MAX_HISTORY_MESSAGES:],
            ]
        threading.Thread(target=_stream, args=(self._bridge, self._request_id, messages, prefs), daemon=True).start()

    # --- voice input --------------------------------------------------------
    def stop_voice(self) -> None:
        """Stop any recording (the microphone is released) and ignore a transcript still coming."""
        self._voice_id += 1
        self._voice_timer.stop()
        recorder, self._recorder = self._recorder, None
        if recorder is not None:
            try:
                recorder.cancel()
            except Exception:  # noqa: BLE001 - closing must never fail the caller
                pass
        self._set_voice_state("idle")
        self._show_voice_message("")

    def hideEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        if self._voice_state == "recording":  # left the Ask page: don't keep listening
            self.stop_voice()
        super().hideEvent(event)

    def _toggle_voice(self) -> None:
        if self._voice_state == "recording":
            self._finish_recording()
        elif self._voice_state == "idle":
            self._start_recording()

    def _start_recording(self) -> None:
        if self._recorder is not None:  # never two recordings at once
            return
        recorder = speech.Recorder()
        try:
            speech.check_packages()
            recorder.start()
        except speech.SpeechError as exc:
            self._show_voice_message(str(exc), error=True)
            return
        except Exception as exc:  # noqa: BLE001
            self._show_voice_message(f"The microphone could not be started: {exc}", error=True)
            return
        self._recorder = recorder
        self._voice_id += 1
        self._set_voice_state("recording")
        self._voice_timer.start()

    def _check_voice_limit(self) -> None:
        if self._recorder is not None and self._recorder.limit_reached:
            self._finish_recording()

    def _finish_recording(self) -> None:
        recorder, self._recorder = self._recorder, None
        self._voice_timer.stop()
        if recorder is None:
            return
        try:
            audio = recorder.stop()
        except Exception as exc:  # noqa: BLE001
            self._set_voice_state("idle")
            self._show_voice_message(f"The recording could not be read: {exc}", error=True)
            return
        self._set_voice_state("transcribing")
        threading.Thread(target=_transcribe, args=(self._voice_bridge, self._voice_id, audio), daemon=True).start()

    def _on_voice_status(self, voice_id: int, message: str) -> None:
        if voice_id == self._voice_id and self._voice_state == "transcribing":
            self._show_voice_message(message)

    def _on_voice_text(self, voice_id: int, text: str) -> None:
        if voice_id != self._voice_id or self._voice_state != "transcribing":
            return
        existing = self.input.text()
        self.input.setText(f"{existing.rstrip()} {text}" if existing.strip() else text)  # never sent automatically
        self.input.setFocus()
        self.input.setCursorPosition(len(self.input.text()))
        self._set_voice_state("idle")
        self._show_voice_message("")

    def _on_voice_failed(self, voice_id: int, message: str) -> None:
        if voice_id != self._voice_id or self._voice_state != "transcribing":
            return
        self._set_voice_state("idle")
        self._show_voice_message(message, error=True)

    def _set_voice_state(self, state: str) -> None:
        self._voice_state = state
        btn = self.mic_btn
        btn.setProperty("state", state)
        btn.setEnabled(state != "transcribing")
        if state == "recording":
            btn.set_icon_name("stop")
            btn._token = "on_primary"
            btn.setToolTip("Listening… click to stop")
            self._show_voice_message("Listening… click the button to stop")
        elif state == "transcribing":
            btn.set_icon_name("mic")
            btn._token = "muted"
            btn.setToolTip("Transcribing…")
            self._show_voice_message("Transcribing…")
        else:
            btn.set_icon_name("mic")
            btn._token = "outline"
            btn.setToolTip("Speak your question")
        btn._refresh()
        btn.style().unpolish(btn)
        btn.style().polish(btn)

    def _show_voice_message(self, message: str, error: bool = False) -> None:
        label = self.voice_status
        label.setText(message)
        label.setProperty("error", "true" if error else "false")
        label.style().unpolish(label)
        label.style().polish(label)
        label.setVisible(bool(message))

    # --- internals --------------------------------------------------------
    def _document_hits(self, text: str) -> list[rag.Chunk]:
        """Chunks of the local documents that answer ``text``; [] for an action request or no match.

        Super-user documents are searched only when the store says the signed-in user is an active SU."""
        is_su = rag.can_see_su_docs(self.session.store, self.session.user)
        if rag.is_action_request(text, in_book_flow=self._book_flow and is_su):
            if is_su and not text.rstrip().endswith("?"):
                self._book_flow = True
            return []
        try:
            return rag.retrieve(text, include_su=is_su)
        except Exception:  # noqa: BLE001 - a broken docs folder must never break chat
            return []

    def _prefs(self) -> dict:
        """The signed-in user's AI preferences, read fresh so changes apply to the next message."""
        user = self.session.user
        try:
            raw = self.session.store.get_profile(user.email)["llm_prefs"] if user else {}
        except ValueError:
            raw = {}
        return llm.normalize_prefs(raw)

    def _reply_locally(self, text: str, books: list[Book] | None = None) -> None:
        """Show an answer the app wrote itself (no model call) and keep it in the conversation."""
        bubble = Bubble(text, "bot")
        self._offer(bubble, books or [])
        self.messages.addWidget(bubble)
        self._history.append({"role": "assistant", "content": text})
        self._scroll_to_end()

    def _offer(self, bubble: Bubble, books: list[Book]) -> None:
        if books and self.session.can_shop:
            bubble.view_book.connect(self.book_requested)
            bubble.set_books(self.session, books)

    def _send_input(self) -> None:
        text = self.input.text()
        if text.strip() and not self.busy:
            self.input.clear()
            self.send(text)

    def _set_busy(self, busy: bool) -> None:
        self.send_btn.setEnabled(not busy)
        self.send_btn.setText("…" if busy else "Send")

    def _scroll_to_end(self) -> None:
        def go() -> None:
            try:
                bar = self.scroll.verticalScrollBar()
                bar.setValue(bar.maximum())
            except RuntimeError:  # the window was closed before the timer fired
                pass

        QTimer.singleShot(0, go)

    def _on_chunk(self, request_id: int, piece: str) -> None:
        if request_id != self._request_id or self._pending is None:
            return
        self._reply += piece
        self._pending.set_text(_strip_all(self._reply, streaming=True))
        self._scroll_to_end()

    def _on_failed(self, request_id: int, message: str) -> None:
        if request_id != self._request_id or self._pending is None:
            return
        if self._hits:
            # The documents were found; only the model that words the answer is down, so
            # show the best passage as written, under the same RAG label.
            shown = f"{rag.passage(self._hits)}\n\n*The assistant could not word an answer: {message}*"
            self._pending.set_text(shown)
            self._history.append({"role": "assistant", "content": rag.passage(self._hits)})
            self._pending = None
            self._set_busy(False)
            self._scroll_to_end()
            return
        self._pending.set_caption("")
        self._pending.label.setProperty("role", "bubble_error")
        self._pending.label.setTextFormat(Qt.TextFormat.PlainText)
        self._pending.set_text(message)
        self._pending.label.style().unpolish(self._pending.label)
        self._pending.label.style().polish(self._pending.label)
        self._history.pop()  # let the user resend the same question
        self._pending = None
        self._set_busy(False)

    def _on_done(self, request_id: int) -> None:
        if request_id != self._request_id or self._pending is None:
            return
        text, books = self._finish_reply(self._reply, act=not self._hits, with_books=True)
        self._history.append({"role": "assistant", "content": text})
        if not text:
            self._pending.set_text("(The model didn't reply. Try asking another way.)")
        else:
            self._pending.set_text(text)
        self._offer(self._pending, books)  # after the stream has finished
        self._pending = None
        self._set_busy(False)
        self._scroll_to_end()

    def _finish_reply(self, raw: str, act: bool = True, with_books: bool = False):
        """The text to show for the model's reply (and, with ``with_books``, the books to offer).

        The cart is never changed here. Markers are stripped, a claim that the cart was
        changed is removed, and catalogue books the reply suggests get an Add to cart button.
        """
        shown = _strip_all(raw)
        books: list[Book] = []
        if act:  # an answer from the documents never opens a form or offers books
            book_line = self._book_draft_line(raw)
            if book_line:
                shown = "\n\n".join(part for part in [shown, book_line] if part)
            if self.session.can_shop:
                books = chat_actions.suggested_books(raw, data.BOOKS)
            shown, claimed = chat_actions.remove_cart_claims(shown)
            if claimed and self.session.can_shop:
                note = chat_actions.TAP_HINT if books else chat_actions.NOT_ADDED_NOTE
                shown = "\n\n".join(part for part in [shown, note] if part)
        return (shown, books) if with_books else shown

    def _book_draft_line(self, raw: str) -> str:
        """Check the assistant's add-book draft (SU only) and say what happens next.

        A complete, valid draft fills in the Add book form; otherwise the app asks
        for what is missing, so a book is never added with a required field left out."""
        user = self.session.user
        if user is None or not user.can_manage_books:
            return ""
        draft = catalog_admin.extract_draft(raw)
        if draft is None:
            return ""
        missing = catalog_admin.missing_fields(draft)
        if missing:
            return catalog_admin.missing_message(missing)
        try:
            fields = catalog_admin.clean_book(draft)
        except catalog_admin.BookFormError as exc:
            return "Some details need fixing before I can fill in the form: " + str(exc)
        existing = catalog_admin.find_duplicate(fields["title"], fields["author"])
        if existing is not None:
            return f"“{existing.title}” by {existing.author} is already in the catalogue, so I didn't fill in the form."
        self._book_flow = False
        self.book_draft_ready.emit(draft)
        return (
            f"I've filled in the **Add book** form for “{fields['title']}” by {fields['author']} "
            f"({fields['category']}, ${fields['price']:.2f}). Check it there and press **Add book** to save it."
        )
