"""Financials tab (super-users only): revenue, orders and shipping, and growth ideas.

Three views behind a segmented control:

* **Overview**: KPI tiles, a chart of revenue per month with the month-to-month
  change, and the top books and categories.
* **Orders**: every order (members and guests), a filter by status with counts,
  and buttons to move orders along: processing, ready to ship, shipped, delivered.
* **AI insights**: suggestions worked out from the data (they work without
  Ollama), plus a button that asks the local model for more. Only totals go to
  the model, never customer names or emails.

The figures come from :mod:`gui.financials`; this page only draws them. The
chart is painted with QPainter in theme colours, so it follows the theme.
"""
from __future__ import annotations

import threading
from datetime import date
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .. import financials, llm
from ..session import Session
from ..store import STATUS_FLOW
from ..theme import c, theme
from ..widgets import Page, SegmentedControl, make_button, make_label, scroll_column
from .catalog import HorizontalRow
from .preferences import set_status

TABLE_MIN_HEIGHT = 340
# Room the rest of the Orders view needs (header, view switch, status chips,
# buttons and hint), so the table can fill whatever height is left.
ORDERS_CHROME_HEIGHT = 330

VIEWS = [("overview", "Overview"), ("orders", "Orders"), ("insights", "AI insights")]
AI_NOTE = "Only totals go to the model: no customer names or emails."


def money(value: float) -> str:
    return f"${value:,.2f}"


def short_money(value: float) -> str:
    """$950, $1.2k: for the chart's axis."""
    return f"${value / 1000:.1f}k" if value >= 1000 else f"${value:.0f}"


def pct_text(pct: float | None, compact: bool = False) -> str:
    """'+12.3%', '-4.0%'; 'new' when there was nothing to compare with."""
    if pct is None:
        return "new"
    if compact:
        return f"{pct:+.0f}%" if abs(pct) < 1000 else ("+999%+" if pct > 0 else "-999%")
    return f"{pct:+.1f}%"


def month_label(key: str) -> str:
    return date(int(key[:4]), int(key[5:]), 1).strftime("%b")


def _clear(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        elif item.layout() is not None:
            _clear(item.layout())


def nice_ceiling(value: float) -> float:
    """A round number at or above ``value`` (for the top of the chart's axis)."""
    if value <= 0:
        return 100.0
    step = 10 ** (len(str(int(value))) - 1)
    for mult in (1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if step * mult >= value:
            return step * mult
    return step * 10


class _Bridge(QObject):
    """Carries the model's reply from the worker thread back to the GUI thread."""

    chunk = Signal(int, str)
    done = Signal(int)
    failed = Signal(int, str)


def _emit(signal, *args) -> None:
    try:
        signal.emit(*args)
    except RuntimeError:  # the page was closed while the model was replying
        pass


def _stream(bridge: _Bridge, request_id: int, messages: list[dict]) -> None:
    try:
        for piece in llm.stream_chat(messages):
            _emit(bridge.chunk, request_id, piece)
    except llm.LLMError as exc:
        _emit(bridge.failed, request_id, str(exc))
    except Exception as exc:  # noqa: BLE001 - show anything else on the page too
        _emit(bridge.failed, request_id, f"Something went wrong talking to the model: {exc}")
    else:
        _emit(bridge.done, request_id)


class _OrdersTable(QTableWidget):
    """A table that says when its width changes, so the page can fit the columns."""

    resized = Signal()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.resized.emit()


class ResponsiveGrid(QWidget):
    """Cards in as many columns as fit (``min_width`` each, at most ``max_cols``)."""

    def __init__(self, min_width: int, max_cols: int, spacing: int = 12) -> None:
        super().__init__()
        self._min_width, self._max_cols, self._spacing = min_width, max_cols, spacing
        self._widgets: list[QWidget] = []
        self._cols = 1
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(spacing)

    @property
    def columns(self) -> int:
        return self._cols

    def set_widgets(self, widgets: list[QWidget]) -> None:
        for w in self._widgets:
            self._grid.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._widgets = list(widgets)
        self._place()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        cols = self._columns_for(self.width())
        if cols != self._cols:
            self._cols = cols
            self._place()

    def _columns_for(self, width: int) -> int:
        return max(1, min(self._max_cols, (width + self._spacing) // (self._min_width + self._spacing)))

    def _place(self) -> None:
        for w in self._widgets:
            self._grid.removeWidget(w)
        for col in range(self._max_cols):
            self._grid.setColumnStretch(col, 1 if col < self._cols else 0)
        for i, w in enumerate(self._widgets):
            self._grid.addWidget(w, i // self._cols, i % self._cols)


class Tile(QFrame):
    """One headline figure: caption, big value and a small line under it."""

    def __init__(self, caption: str, value: str, note: str = "") -> None:
        super().__init__()
        self.setProperty("card", True)
        col = QVBoxLayout(self)
        col.setContentsMargins(14, 12, 14, 12)
        col.setSpacing(2)
        col.addWidget(make_label(caption, "author", wrap=True))
        self.value = make_label(value, "h2")
        col.addWidget(self.value)
        self.note = make_label(note, "author", wrap=True)
        self.note.setVisible(bool(note))
        col.addWidget(self.note)
        col.addStretch()


def card(title: str, subtitle: str = "") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setProperty("card", True)
    col = QVBoxLayout(frame)
    col.setContentsMargins(16, 14, 16, 16)
    col.setSpacing(8)
    col.addWidget(make_label(title, "h3"))
    if subtitle:
        col.addWidget(make_label(subtitle, "author", wrap=True))
    return frame, col


class MonthlyChart(QWidget):
    """Bars of revenue per month, each topped with its change on the month before.

    Painted with theme tokens (so it follows light, dark and mint) and redrawn when the
    theme changes. Hover a bar for the exact figure."""

    LEFT, RIGHT, TOP, BOTTOM = 44, 8, 26, 34

    def __init__(self) -> None:
        super().__init__()
        self.setMinimumHeight(270)
        self.setMouseTracking(True)
        self._months: list[dict] = []
        self._partial: str | None = None  # the month still in progress
        theme.changed.connect(self.update)

    def set_months(self, months: list[dict], current: str | None = None) -> None:
        self._months = months
        self._partial = current
        self.setAccessibleDescription("Revenue per month: " + "; ".join(
            f"{m['month']} {money(m['revenue'])}" for m in months))
        self.update()

    # --- geometry ---------------------------------------------------------
    def _plot(self) -> QRectF:
        return QRectF(self.LEFT, self.TOP, max(1, self.width() - self.LEFT - self.RIGHT),
                      max(1, self.height() - self.TOP - self.BOTTOM))

    def _axis_max(self) -> float:
        return nice_ceiling(max((m["revenue"] for m in self._months), default=0.0) * 1.08)

    def bar_rect(self, index: int) -> QRectF:
        plot, top = self._plot(), self._axis_max()
        slot = plot.width() / max(1, len(self._months))
        width = slot * 0.62
        height = plot.height() * self._months[index]["revenue"] / top
        return QRectF(plot.left() + slot * index + (slot - width) / 2, plot.bottom() - height, width, height)

    def bar_at(self, x: float) -> int | None:
        plot = self._plot()
        if not self._months or not plot.left() <= x < plot.right():
            return None
        return int((x - plot.left()) / (plot.width() / len(self._months)))

    def tooltip_for(self, index: int) -> str:
        m = self._months[index]
        key = m["month"]
        name = date(int(key[:4]), int(key[5:]), 1).strftime("%B %Y")
        if key == self._partial:
            name += " (so far)"
        change = "" if m["change_pct"] is None else f"\n{pct_text(m['change_pct'])} on the month before"
        noun = "order" if m["orders"] == 1 else "orders"
        return f"{name}\n{money(m['revenue'])} from {m['orders']} {noun}{change}"

    # --- events -----------------------------------------------------------
    def mouseMoveEvent(self, event) -> None:
        index = self.bar_at(event.position().x())
        if index is None:
            QToolTip.hideText()
        else:
            QToolTip.showText(event.globalPosition().toPoint(), self.tooltip_for(index), self)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event) -> None:
        QToolTip.hideText()
        super().leaveEvent(event)

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        plot, top = self._plot(), self._axis_max()
        small = QFont(self.font())
        small.setPixelSize(11)
        p.setFont(small)
        # gridlines and the value axis
        for step in range(5):
            y = plot.bottom() - plot.height() * step / 4
            p.setPen(QPen(c("border"), 1))
            p.drawLine(QPointF(plot.left(), y), QPointF(plot.right(), y))
            p.setPen(c("muted"))
            p.drawText(QRectF(0, y - 8, self.LEFT - 6, 16),
                       int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter), short_money(top * step / 4))
        if not self._months:
            return
        slot = plot.width() / len(self._months)
        up, down, flat = c("link"), c("error"), c("muted")
        for i, m in enumerate(self._months):
            rect = self.bar_rect(i)
            fill = QColor(c("progress_fill"))
            if m["month"] == self._partial:  # not over yet: lighter, with a dashed outline
                fill.setAlpha(120)
                p.setPen(QPen(c("progress_fill"), 1.2, Qt.PenStyle.DashLine))
            else:
                p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(fill)
            if rect.height() >= 1:
                p.drawRoundedRect(rect, 3, 3)
            # change on the month before, above the bar
            pct = m["change_pct"]
            if pct is None and not m["revenue"]:
                label, color = "", flat
            else:
                label = pct_text(pct, compact=True) + ("*" if m["month"] == self._partial else "")
                color = flat if pct is None else (up if pct >= 0 else down)
            p.setPen(color)
            bold = QFont(small)
            bold.setBold(True)
            bold.setPixelSize(10)
            p.setFont(bold)
            p.drawText(QRectF(plot.left() + slot * i - 4, rect.top() - 18, slot + 8, 16),
                       int(Qt.AlignmentFlag.AlignCenter), label)
            # month name, and the year under the first month and every January
            p.setFont(small)
            p.setPen(c("muted"))
            first_of_year = i == 0 or m["month"].endswith("-01")
            p.drawText(QRectF(plot.left() + slot * i, plot.bottom() + 4, slot, 14),
                       int(Qt.AlignmentFlag.AlignCenter), month_label(m["month"]))
            if first_of_year:
                year = QFont(small)
                year.setPixelSize(9)
                p.setFont(year)
                p.drawText(QRectF(plot.left() + slot * i - 6, plot.bottom() + 18, slot + 12, 12),
                           int(Qt.AlignmentFlag.AlignCenter), m["month"][:4])
                p.setFont(small)
        p.end()


class FinancialsPage(Page):
    def __init__(self, session: Session) -> None:
        super().__init__()
        self.session = session
        self.last_overview: dict | None = None
        self._request_id = 0
        self._bridge = _Bridge(self)
        self._bridge.chunk.connect(self._on_chunk)
        self._bridge.done.connect(self._on_done)
        self._bridge.failed.connect(self._on_failed)
        self._ai_text = ""
        self._insight_bars: list[tuple[QFrame, str]] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        scroll, col = scroll_column(max_width=1000)
        outer.addWidget(scroll)

        header = QHBoxLayout()
        header.addWidget(make_label("Financials", "h2"))
        header.addStretch()
        self.export_btn = make_button("Export CSV", "outline", height=40)
        self.export_btn.setToolTip("Save orders.csv and monthly_summary.csv for Excel")
        self.export_btn.clicked.connect(lambda: self.export_csv())
        header.addWidget(self.export_btn)
        col.addLayout(header)
        self.intro = make_label(
            "Revenue is what customers paid, tax included. Guest orders count too.", "muted", wrap=True)
        col.addWidget(self.intro)
        self.export_status = make_label("", "muted", wrap=True)
        self.export_status.hide()
        col.addWidget(self.export_status)

        self.views = SegmentedControl(VIEWS)
        self.views.changed.connect(self._show_view)
        col.addWidget(self.views)

        self.denied = make_label("Only super-users can see the financials.", "error", wrap=True)
        self.denied.hide()
        col.addWidget(self.denied)

        self.overview_panel = self._build_overview()
        self.orders_panel = self._build_orders()
        self.insights_panel = self._build_insights()
        for panel in (self.overview_panel, self.orders_panel, self.insights_panel):
            panel.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
            col.addWidget(panel)
        col.addStretch()
        self._show_view("overview")

        session.user_changed.connect(self.refresh)
        session.orders_changed.connect(self.refresh)
        theme.changed.connect(self._restyle_insights)

    # --- building ---------------------------------------------------------
    def _build_overview(self) -> QWidget:
        panel = QWidget()
        col = QVBoxLayout(panel)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(12)
        self.tiles = ResponsiveGrid(170, 4)
        col.addWidget(self.tiles)
        chart_card, chart_col = card("Revenue by month", "The label on each bar is the change on the month before (* = month still in progress). Hover a bar for the exact figure.")
        self.chart = MonthlyChart()
        chart_col.addWidget(self.chart)
        col.addWidget(chart_card)
        self.tops = ResponsiveGrid(360, 2)
        col.addWidget(self.tops)
        return panel

    def _build_orders(self) -> QWidget:
        panel = QWidget()
        col = QVBoxLayout(panel)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(10)
        self.status_row = HorizontalRow(44)
        self.status_filter = "all"
        self.status_group = QButtonGroup(self)
        self.status_group.setExclusive(True)
        self.status_chips: dict[str, object] = {}
        for key, label in [("all", "All"), *[(s, financials.STATUS_LABELS[s]) for s in STATUS_FLOW]]:
            chip = make_button(label, "chip", height=38)
            chip.setCheckable(True)
            chip.setChecked(key == "all")
            chip.clicked.connect(lambda _=False, k=key: self.set_status_filter(k))
            self.status_group.addButton(chip)
            self.status_chips[key] = chip
        self.status_row.set_widgets(list(self.status_chips.values()))
        col.addWidget(self.status_row)

        self.table = _OrdersTable(0, 6)
        self.table.resized.connect(self._fit_columns)
        self.table.setHorizontalHeaderLabels(["Order", "Date", "Customer", "Items", "Total", "Status"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(False)
        self.table.setMinimumHeight(TABLE_MIN_HEIGHT)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setStretchLastSection(False)
        self._fixed_widths = [62, 92, 0, 50, 80, 112]
        self.table.itemSelectionChanged.connect(self._selection_changed)
        col.addWidget(self.table)

        actions = QHBoxLayout()
        self.advance_btn = make_button("Advance selected", "primary", height=42)
        self.advance_btn.clicked.connect(lambda: self.advance_selected())
        self.select_btn = make_button("Select all shown", "outline", height=42)
        self.select_btn.clicked.connect(self.table.selectAll)
        actions.addWidget(self.advance_btn)
        actions.addWidget(self.select_btn)
        actions.addStretch()
        col.addLayout(actions)
        self.orders_status = make_label("", "muted", wrap=True)
        self.orders_status.hide()
        col.addWidget(self.orders_status)
        self.orders_hint = make_label(
            "Each press moves the selected orders one step: processing, ready to ship, shipped, delivered. "
            "Customers see the new status in their Orders tab.", "author", wrap=True)
        col.addWidget(self.orders_hint)
        self._fit_columns()
        self._selection_changed()
        return panel

    def _build_insights(self) -> QWidget:
        panel = QWidget()
        col = QVBoxLayout(panel)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(12)
        col.addWidget(make_label("Suggestions from your data", "h3"))
        col.addWidget(make_label("Worked out from your orders, so they are here even when the AI is off.", "muted", wrap=True))
        self.insight_list = QVBoxLayout()
        self.insight_list.setSpacing(10)
        col.addLayout(self.insight_list)

        ai_card, ai_col = card("Ask the AI for more", f"{AI_NOTE} Model: {llm.MODEL}.")
        self.ai_btn = make_button("Generate AI insights", "primary", height=44)
        self.ai_btn.clicked.connect(self.generate_ai)
        ai_col.addWidget(self.ai_btn, 0, Qt.AlignmentFlag.AlignLeft)
        self.ai_status = make_label("", "error", wrap=True)
        self.ai_status.hide()
        ai_col.addWidget(self.ai_status)
        self.ai_text = make_label("", None, wrap=True)
        self.ai_text.setTextFormat(Qt.TextFormat.MarkdownText)
        self.ai_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.ai_text.hide()
        ai_col.addWidget(self.ai_text)
        col.addWidget(ai_card)
        return panel

    # --- public -----------------------------------------------------------
    @property
    def view(self) -> str:
        return self.views.current

    def show_view(self, key: str) -> None:
        self.views.set_current(key)
        self._show_view(key)

    def set_status_filter(self, key: str) -> None:
        self.status_filter = key
        self.status_chips[key].setChecked(True)
        self._load_orders()

    def refresh(self) -> None:
        """Reload every figure from the store (does nothing visible unless an SU is signed in)."""
        user = self.session.user
        try:
            overview = financials.overview(self.session.store, user)
        except PermissionError:
            self.last_overview = None
            self.denied.show()
            self.views.hide()
            for panel in (self.overview_panel, self.orders_panel, self.insights_panel):
                panel.hide()
            return
        self.denied.hide()
        self.views.show()
        self._show_view(self.views.current)
        self.last_overview = overview
        self._load_overview(overview)
        self._load_orders(overview["status_counts"])
        self._load_insights()

    def export_csv(self, folder: str | Path | None = None) -> list[Path]:
        """Save orders.csv and monthly_summary.csv into ``folder`` (a folder picker when None)."""
        if folder is None:
            folder = QFileDialog.getExistingDirectory(self, "Choose a folder for the CSV files")
            if not folder:
                return []
            existing = [n for n in (financials.ORDERS_FILE, financials.MONTHLY_FILE) if (Path(folder) / n).exists()]
            if existing and QMessageBox.question(
                self, "Replace files?", f"{' and '.join(existing)} already in this folder. Replace?"
            ) != QMessageBox.StandardButton.Yes:
                return []
        try:
            paths = financials.export_all(self.session.store, self.session.user, folder)
        except (PermissionError, OSError) as exc:
            set_status(self.export_status, f"Couldn't save the files: {exc}")
            return []
        set_status(self.export_status, f"Saved {', '.join(p.name for p in paths)} to {Path(folder)}. Open them in Excel.", ok=True)
        return paths

    def advance_selected(self) -> list[int]:
        """Move the selected orders one step on. Returns the order numbers that changed."""
        numbers = self.selected_numbers()
        if not numbers:
            return []
        try:
            changed = financials.advance_orders(self.session.store, self.session.user, numbers)
        except PermissionError as exc:
            set_status(self.orders_status, str(exc))
            return []
        left = len(numbers) - len(changed)
        message = f"Moved {len(changed)} order{'s' if len(changed) != 1 else ''} on."
        if left:
            message += f" {left} already delivered, left alone."
        set_status(self.orders_status, message, ok=True)
        self.session.orders_changed.emit()  # refreshes this page and customers' tracking
        return changed

    def selected_numbers(self) -> list[int]:
        rows = {index.row() for index in self.table.selectionModel().selectedRows()}
        return [int(self.table.item(r, 0).text().lstrip("#")) for r in sorted(rows)]

    def select_numbers(self, numbers: list[int]) -> None:
        self.table.clearSelection()
        for row in range(self.table.rowCount()):
            if int(self.table.item(row, 0).text().lstrip("#")) in numbers:
                self.table.selectRow(row)

    def generate_ai(self) -> None:
        """Ask the local model for growth ideas, streaming the reply in."""
        if self._ai_busy():
            return
        try:
            messages = financials.ai_messages(financials.ai_report(self.session.store, self.session.user))
        except PermissionError as exc:
            set_status(self.ai_status, str(exc))
            return
        self._request_id += 1
        self._ai_text = ""
        self.ai_text.hide()
        set_status(self.ai_status, f"Asking {llm.MODEL}…", ok=True)
        self.ai_btn.setEnabled(False)
        threading.Thread(target=_stream, args=(self._bridge, self._request_id, messages), daemon=True).start()

    # --- internals --------------------------------------------------------
    def _ai_busy(self) -> bool:
        return not self.ai_btn.isEnabled()

    def _show_view(self, key: str) -> None:
        if not self.denied.isHidden():
            return
        self.overview_panel.setVisible(key == "overview")
        self.orders_panel.setVisible(key == "orders")
        self.insights_panel.setVisible(key == "insights")

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # Fill the window with orders instead of a short table above empty space.
        self.table.setFixedHeight(max(TABLE_MIN_HEIGHT, self.height() - ORDERS_CHROME_HEIGHT))
        self._fit_columns()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if self.session.user is not None:
            self.refresh()  # figures may have changed since the tab was last open
        self._fit_columns()

    def _fit_columns(self) -> None:
        """Fixed column widths, with the Customer column taking the spare room (and scrolling on a phone)."""
        spare = self.table.viewport().width() - sum(self._fixed_widths)
        widths = [w or max(250, spare) for w in self._fixed_widths]
        for i, w in enumerate(widths):
            self.table.setColumnWidth(i, w)

    def _load_overview(self, o: dict) -> None:
        change = "" if o["month_change_pct"] is None else f"{pct_text(o['month_change_pct'])} on last month (full month)"
        self.tiles.set_widgets([
            Tile("Total revenue", money(o["total_revenue"]), "After discounts, tax included"),
            Tile("This month so far", money(o["this_month"]), change),
            Tile("Last month", money(o["last_month"])),
            Tile("Orders", f"{o['orders']:,}"),
            Tile("Average order", money(o["average_order_value"])),
            Tile("Tax collected", money(o["tax_collected"])),
            Tile("Discounts given", money(o["discounts_given"])),
            Tile("Guests vs members", f"{o['guest_share_pct']:.0f}% / {o['member_share_pct']:.0f}%",
                 f"Guests {money(o['guest_revenue'])}, members {money(o['member_revenue'])}"),
        ])
        self.chart.set_months(o["months"], current=o["months"][-1]["month"] if o["months"] else None)

        books_card, books_col = card("Top books by revenue")
        for i, row in enumerate(o["top_books"], 1):
            books_col.addLayout(self._top_row(f"{i}. {row['title']}", money(row["revenue"]), f"{row['quantity']} sold"))
        if not o["top_books"]:
            books_col.addWidget(make_label("No sales yet.", "muted"))
        cats_card, cats_col = card("Top categories by revenue")
        for i, row in enumerate(o["top_categories"], 1):
            cats_col.addLayout(self._top_row(f"{i}. {row['category']}", money(row["revenue"]), f"{row['quantity']} sold"))
        if not o["top_categories"]:
            cats_col.addWidget(make_label("No sales yet.", "muted"))
        self.tops.set_widgets([books_card, cats_card])

    @staticmethod
    def _top_row(name: str, amount: str, detail: str) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(make_label(name, None, wrap=True), 1)
        text = QVBoxLayout()
        text.setSpacing(0)
        text.addWidget(make_label(amount, "price", align=Qt.AlignmentFlag.AlignRight))
        text.addWidget(make_label(detail, "author", align=Qt.AlignmentFlag.AlignRight))
        row.addLayout(text)
        return row

    def _load_orders(self, counts: dict | None = None) -> None:
        user, store = self.session.user, self.session.store
        try:
            counts = counts or financials.status_counts(store, user)
            rows = financials.order_rows(store, user, None if self.status_filter == "all" else self.status_filter)
        except PermissionError:
            return
        self.status_chips["all"].setText(f"All {sum(counts.values())}")
        for status in STATUS_FLOW:
            self.status_chips[status].setText(f"{financials.STATUS_LABELS[status]} {counts.get(status, 0)}")
        self.table.setUpdatesEnabled(False)
        kept = set(self.selected_numbers())
        self.table.clearSelection()
        self.table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            cells = [
                f"#{row['number']}", row["placed"], row["customer"], str(row["items"]),
                money(row["total"]), financials.STATUS_LABELS[row["status"]],
            ]
            for column, text in enumerate(cells):
                item = QTableWidgetItem(text)
                item.setToolTip(row["customer"] if column == 2 else text)
                if column in (3, 4):
                    item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, column, item)
        self.table.setUpdatesEnabled(True)
        if kept:
            self.select_numbers(list(kept))
        self._selection_changed()

    def _selection_changed(self) -> None:
        count = len(self.selected_numbers())
        self.advance_btn.setEnabled(count > 0)
        self.advance_btn.setText(f"Advance {count} selected" if count else "Advance selected")

    def _load_insights(self) -> None:
        _clear(self.insight_list)
        self._insight_bars = []
        try:
            items = financials.insights(self.session.store, self.session.user)
        except PermissionError:
            return
        for item in items:
            frame = QFrame()
            frame.setProperty("card", True)
            row = QHBoxLayout(frame)
            row.setContentsMargins(0, 0, 14, 0)
            row.setSpacing(12)
            bar = QFrame()
            bar.setFixedWidth(5)
            row.addWidget(bar)
            text = QVBoxLayout()
            text.setContentsMargins(0, 12, 0, 12)
            text.setSpacing(2)
            text.addWidget(make_label(item["title"], "h3"))
            text.addWidget(make_label(item["detail"], "caption", wrap=True))
            row.addLayout(text, 1)
            self._insight_bars.append((bar, item["tone"]))
            self.insight_list.addWidget(frame)
        self._restyle_insights()

    def _restyle_insights(self) -> None:
        tokens = {"good": "link", "warn": "error", "info": "muted"}
        for bar, tone in self._insight_bars:
            bar.setStyleSheet(f"background: {c(tokens.get(tone, 'muted')).name()}; border-radius: 2px;")

    def _on_chunk(self, request_id: int, piece: str) -> None:
        if request_id != self._request_id:
            return
        self._ai_text += piece
        self.ai_status.hide()
        self.ai_text.setText(self._ai_text)
        self.ai_text.show()

    def _on_done(self, request_id: int) -> None:
        if request_id != self._request_id:
            return
        self.ai_btn.setEnabled(True)
        self.ai_btn.setText("Generate again")
        if not self._ai_text.strip():
            set_status(self.ai_status, "The model didn't write anything. Try again.")

    def _on_failed(self, request_id: int, message: str) -> None:
        if request_id != self._request_id:
            return
        self.ai_btn.setEnabled(True)
        set_status(self.ai_status, f"The AI insights need the local model. {message} "
                                   "The suggestions above still work without it.")
