"""Financials for super-users: figures, the order list, shipping, insights and CSV export.

Every public function takes the store and the acting user and raises
PermissionError unless that user is a signed-in SU (checked against the store,
like :mod:`gui.accounts_admin`). Nothing here depends on Qt, so it is easy to
test; the Financials tab (``gui/pages/financials.py``) only draws what these
functions return.

Money: "revenue" is what customers paid, tax included (``reports.order_revenue``).
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import date
from pathlib import Path

from . import llm, rag, reports
from .data import User, book_by_id
from .store import STATUS_FLOW, Store

STATUS_LABELS = {
    "processing": "Processing",
    "ready to ship": "Ready to ship",
    "shipped": "Shipped",
    "delivered": "Delivered",
}
ORDERS_FILE = "orders.csv"
MONTHLY_FILE = "monthly_summary.csv"
ORDER_COLUMNS = [
    "order_number", "date", "month", "customer_type", "customer", "status", "item_count",
    "book_titles", "subtotal", "discount", "tax", "total", "billing_zip",
]
MONTHLY_COLUMNS = ["month", "orders", "revenue", "change_vs_previous", "change_pct"]


def _require_su(store: Store, actor: User | None) -> None:
    record = store.get_user(actor.email) if actor is not None and not actor.is_visitor else None
    if record is None or record.get("role") != "SU" or record.get("suspended", False):
        raise PermissionError("Only a super-user can see the financials.")


def _orders(store: Store, actor: User | None) -> list[dict]:
    _require_su(store, actor)
    return store.all_orders()


def normalize_status(status: str | None) -> str:
    """Any status the app doesn't know (older data, "placed") counts as processing."""
    return status if status in STATUS_FLOW else "processing"


# --------------------------------------------------------------------------
# Overview
# --------------------------------------------------------------------------
def overview(store: Store, actor: User | None, today: date | None = None) -> dict:
    """Everything the Overview view shows."""
    orders = _orders(store, actor)
    today = today or date.today()
    monthly = reports.monthly_series(orders, reports.month_keys(today))
    this_month, last_month = monthly[-1], monthly[-2]
    revenue = round(sum(reports.order_revenue(o) for o in orders), 2)
    split = reports.split_by_customer(orders)
    count = len(orders)
    return {
        "total_revenue": revenue,
        "this_month": this_month["revenue"],
        "last_month": last_month["revenue"],
        "month_change_pct": this_month["change_pct"],
        "orders": count,
        "average_order_value": round(revenue / count, 2) if count else 0.0,
        "tax_collected": round(sum(o.get("tax_amount") or 0.0 for o in orders), 2),
        "discounts_given": round(sum(o.get("discount_amount", 0.0) for o in orders), 2),
        "guest_orders": split["guest"]["orders"],
        "member_orders": split["member"]["orders"],
        "guest_revenue": split["guest"]["revenue"],
        "member_revenue": split["member"]["revenue"],
        "guest_share_pct": round(split["guest"]["revenue"] / revenue * 100, 1) if revenue else 0.0,
        "member_share_pct": round(split["member"]["revenue"] / revenue * 100, 1) if revenue else 0.0,
        "months": monthly,
        "top_books": reports.top_books(orders, 5),
        "top_categories": reports.top_categories(orders, 5),
        "status_counts": status_counts(store, actor),
    }


def monthly_summary(store: Store, actor: User | None, today: date | None = None) -> list[dict]:
    """Revenue for every month from the first order to ``today``'s month (empty months included)."""
    orders = _orders(store, actor)
    today = today or date.today()
    if not orders:
        return reports.monthly_series([], reports.month_keys(today, 1))
    first = min(reports.order_month(o) for o in orders)
    span = (today.year - int(first[:4])) * 12 + today.month - int(first[5:]) + 1
    return reports.monthly_series(orders, reports.month_keys(today, max(span, 1)))


# --------------------------------------------------------------------------
# Orders: list, counts, shipping
# --------------------------------------------------------------------------
def order_rows(store: Store, actor: User | None, status: str | None = None) -> list[dict]:
    """Every order (members and guests), newest first, optionally one status only."""
    rows = []
    for order in _orders(store, actor):
        state = normalize_status(order.get("status"))
        if status and state != status:
            continue
        guest = reports.is_guest(order)
        email = order.get("customer_email", "")
        name = order.get("customer_name", "")
        if guest:
            customer = f"Guest {email}"
        else:
            customer = f"{name} ({email})" if name else email
        rows.append({
            "number": order["number"],
            "placed": order["placed"],
            "customer": customer,
            "guest": guest,
            "items": len(order.get("book_ids", [])),
            "total": round(reports.order_revenue(order), 2),
            "status": state,
        })
    rows.sort(key=lambda r: (r["placed"], r["number"]), reverse=True)
    return rows


def status_counts(store: Store, actor: User | None) -> dict[str, int]:
    """Orders per fulfilment status, every status present (0 when empty)."""
    counts = dict.fromkeys(STATUS_FLOW, 0)
    for order in _orders(store, actor):
        counts[normalize_status(order.get("status"))] += 1
    return counts


def advance_orders(store: Store, actor: User | None, numbers: list[int], to: str | None = None) -> list[int]:
    """Move the orders on one step (or to ``to``): processing, ready to ship, shipped, delivered.
    Returns the numbers that changed. Customers' tracking follows (``progress`` is updated too)."""
    _require_su(store, actor)
    return store.advance_order_status(list(numbers), to)


def next_status(status: str) -> str | None:
    """The step after ``status``, or None when it is delivered."""
    index = STATUS_FLOW.index(normalize_status(status))
    return STATUS_FLOW[index + 1] if index + 1 < len(STATUS_FLOW) else None


# --------------------------------------------------------------------------
# Insights
# --------------------------------------------------------------------------
def _money(value: float) -> str:
    return f"${value:,.2f}"


def _month_name(key: str) -> str:
    return date(int(key[:4]), int(key[5:]), 1).strftime("%b %Y")


def _to_order_titles(store: Store) -> list[str]:
    """Books on the review To-Order list (read-only, so no taboo-word setup is written)."""
    titles = []
    for book_id in store.review_book_ids():
        book = book_by_id(book_id)
        reviews = store.get_reviews(book_id)
        if book is None or len(reviews) <= 3:
            continue
        weights = [2.0 if r.get("verified_buyer") else 1.0 for r in reviews]
        average = sum(float(r["stars"]) * w for r, w in zip(reviews, weights)) / sum(weights)
        if average > 4.0:
            titles.append(book.title)
    return sorted(titles)


def insights(store: Store, actor: User | None, today: date | None = None) -> list[dict]:
    """Rule-based suggestions from the data: [{"title", "detail", "tone"}] (tone: good, warn or info).
    These need no AI, so they work with Ollama off."""
    orders = _orders(store, actor)
    today = today or date.today()
    out: list[dict] = []

    def add(title: str, detail: str, tone: str = "info") -> None:
        out.append({"title": title, "detail": detail, "tone": tone})

    if not orders:
        add("No orders yet", "Insights appear once customers start ordering. Until then, add books and promote the store.")
        return out

    monthly = reports.monthly_series(orders, reports.month_keys(today))
    active = [m for m in monthly[:-1] if m["orders"]]  # finished months only
    if len(active) >= 2:
        best = max(active, key=lambda m: m["revenue"])
        worst = min(active, key=lambda m: m["revenue"])
        add("Best month", f"{_month_name(best['month'])} brought in {_money(best['revenue'])} from {best['orders']} orders. "
                          "Plan stock and promotions around the same season next year.", "good")
        add("Slowest month", f"{_month_name(worst['month'])} was the quietest at {_money(worst['revenue'])}. "
                             "A discount code or email push in that month could even out the year.", "warn")

    this_month, last_month = monthly[-1], monthly[-2]
    if last_month["revenue"] and this_month["revenue"]:
        # The month isn't over, so compare revenue per day rather than the totals.
        days_last = (date(today.year, today.month, 1) - date.resolution).day
        pace, last_pace = this_month["revenue"] / today.day, last_month["revenue"] / days_last
        change = reports.pct_change(pace, last_pace)
        word = "up" if change >= 0 else "down"
        add("This month's pace", f"{_money(pace)} a day so far, {word} {abs(change):.1f}% on last month's "
            f"{_money(last_pace)} a day ({_money(this_month['revenue'])} in {today.day} days).",
            "good" if change >= 0 else "warn")

    aov_now = this_month["revenue"] / this_month["orders"] if this_month["orders"] else None
    aov_before = last_month["revenue"] / last_month["orders"] if last_month["orders"] else None
    if aov_now is not None and aov_before is not None:
        gap = aov_now - aov_before
        add("Average order value",
            f"{_money(aov_now)} this month against {_money(aov_before)} last month "
            f"({'up' if gap >= 0 else 'down'} {_money(abs(gap))}). "
            "Bundles or a small free-shipping threshold nudge customers to add one more book.",
            "good" if gap >= 0 else "warn")

    out += _category_trends(orders, today)

    users = {u["email"]: u for u in store.list_users()}
    vip = sum(u.get("role") == "VC" for u in users.values())
    customers = sum(u.get("role") in ("RC", "VC") for u in users.values())
    if customers:
        vip_revenue = sum(
            reports.order_revenue(o) for o in orders
            if not reports.is_guest(o) and users.get(o["customer_email"], {}).get("role") == "VC"
        )
        total = sum(reports.order_revenue(o) for o in orders)
        add("VIP customers",
            f"{vip} of {customers} customers ({vip / customers * 100:.0f}%) are VIPs and they account for "
            f"{vip_revenue / total * 100:.0f}% of revenue. Customers close to the VIP threshold "
            "(more than 3 orders or $200) are worth a nudge.", "info")

    guests = [o for o in orders if reports.is_guest(o)]
    if guests:
        guest_emails = {o["customer_email"] for o in guests}
        converted = len(guest_emails & set(users))
        share = len(guests) / len(orders) * 100
        add("Guest conversion",
            f"{len(guests)} orders ({share:.0f}%) came from {len(guest_emails)} guest email addresses; "
            f"{converted} of them later created an account. "
            "Offer account sign-up on the receipt page: members can earn VIP pricing and come back.",
            "warn" if converted < len(guest_emails) / 2 else "good")

    waiting = sum(1 for o in orders if normalize_status(o.get("status")) == "ready to ship")
    if waiting:
        add("Orders ready to ship", f"{waiting} order{'s are' if waiting != 1 else ' is'} packed and waiting. "
            "Open the Orders view to mark them shipped.", "warn")

    titles = _to_order_titles(store)
    if titles:
        add("Reorder candidates", "Highly rated books on the To-Order list: " + ", ".join(titles[:5])
            + ". Keep them in stock and feature them on Home.", "good")
    return out


def _category_trends(orders: list[dict], today: date) -> list[dict]:
    """Categories whose revenue changed most between the last 3 months and the 3 before."""
    keys = reports.month_keys(today, 6)
    recent, earlier = set(keys[3:]), set(keys[:3])
    now = reports.revenue_by_category([o for o in orders if reports.order_month(o) in recent])
    before = reports.revenue_by_category([o for o in orders if reports.order_month(o) in earlier])
    moves = []
    for category in set(now) | set(before):
        a, b = now.get(category, {}).get("revenue", 0.0), before.get(category, {}).get("revenue", 0.0)
        if b >= 20:  # ignore categories with almost no earlier sales
            moves.append((reports.pct_change(a, b), category))
    out = []
    if moves:
        up, down = max(moves), min(moves)
        if up[0] > 0:
            out.append({"title": "Trending up", "tone": "good",
                        "detail": f"{up[1]} revenue is up {up[0]:.0f}% over the last 3 months. Feature it on Home."})
        if down[0] < 0:
            out.append({"title": "Trending down", "tone": "warn",
                        "detail": f"{down[1]} revenue is down {abs(down[0]):.0f}% over the last 3 months. "
                                  "Check stock and try a promotion."})
    return out


# --------------------------------------------------------------------------
# Local-model insights (aggregated figures only: no names or emails)
# --------------------------------------------------------------------------
def ai_report(store: Store, actor: User | None, today: date | None = None) -> dict:
    """The compact aggregated report sent to the local model. It holds no customer names or emails."""
    _require_su(store, actor)
    report = store.financial_summary()
    report.pop("orders_by_day", None)
    report["rule_based_insights"] = [f"{i['title']}: {i['detail']}" for i in insights(store, actor, today)]
    return report


def playbook_text(report: dict) -> str:
    """The parts of the revenue playbook (docs/su/ai_suggestions.md) that fit this report's insights.
    It is general advice with no figures, so it holds no customer data."""
    query = " ".join(map(str, report.get("rule_based_insights", []))) or "revenue growth"
    try:
        chunks = rag.playbook_chunks(query)
    except Exception:  # noqa: BLE001 - missing docs must not stop the insights
        return ""
    return "\n\n".join(f"{c.heading}: {c.text}" for c in chunks)


def ai_messages(report: dict, playbook: bool = True) -> list[dict]:
    """Chat messages asking the model for growth ideas from ``report``, grounded in the revenue playbook."""
    advice = playbook_text(report) if playbook else ""
    system = "\n".join([
        "You are a business analyst for a small online bookstore.",
        "Use only the JSON report below. Do not invent figures, and do not confuse revenue with profit.",
        "Revenue includes sales tax. Amounts are US dollars.",
        "",
        "Report:",
        json.dumps(report, separators=(",", ":")),
        *(["", "Playbook of levers to draw on (general advice, no figures; pick the ones the report supports):", advice] if advice else []),
    ])
    user = (
        "Give 5 short, concrete suggestions to grow revenue and help customers buy more, "
        "each tied to a figure in the report. Use a numbered list."
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def stream_ai_insights(store: Store, actor: User | None):
    """Yield the model's reply in pieces. Raises PermissionError, or llm.LLMError if Ollama is unavailable."""
    yield from llm.stream_chat(ai_messages(ai_report(store, actor)))


# --------------------------------------------------------------------------
# CSV export for Excel
# --------------------------------------------------------------------------
def csv_safe(value) -> str:
    """Text for a CSV cell that Excel will not run as a formula: a leading = + - @
    tab or carriage return gets a ' in front."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _num(value: float | None) -> str:
    return "" if value is None else f"{value:.2f}"


def order_csv_rows(store: Store, actor: User | None) -> list[list[str]]:
    """Header plus one row per order, oldest first. Numbers are plain (no $)."""
    rows = [ORDER_COLUMNS]
    for order in _orders(store, actor):
        titles = [b.title for b in map(book_by_id, order.get("book_ids", [])) if b is not None]
        merchandise = float(order.get("total", 0.0))
        discount = float(order.get("discount_amount", 0.0))
        subtotal = order.get("subtotal")
        rows.append([
            str(order["number"]),
            str(order["placed"]),
            reports.order_month(order),
            "guest" if reports.is_guest(order) else "member",
            csv_safe(order.get("customer_email", "")),
            normalize_status(order.get("status")),
            str(len(order.get("book_ids", []))),
            csv_safe("; ".join(titles)),
            _num(float(subtotal) if subtotal is not None else merchandise + discount),
            _num(discount),
            _num(float(order.get("tax_amount") or 0.0)),
            _num(reports.order_revenue(order)),
            csv_safe(((order.get("billing_address") or {}).get("zip")) or ""),
        ])
    return rows


def monthly_csv_rows(store: Store, actor: User | None, today: date | None = None) -> list[list[str]]:
    rows = [MONTHLY_COLUMNS]
    for m in monthly_summary(store, actor, today):
        rows.append([
            m["month"], str(m["orders"]), _num(m["revenue"]), _num(m["change"]),
            "" if m["change_pct"] is None else f"{m['change_pct']:.1f}",
        ])
    return rows


def _write(path: Path | str, rows: list[list[str]]) -> Path:
    path = Path(path)
    # utf-8-sig puts a byte-order mark first, which is how Excel knows it is UTF-8.
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        csv.writer(handle).writerows(rows)
    return path


def write_orders_csv(store: Store, actor: User | None, path: Path | str) -> Path:
    return _write(path, order_csv_rows(store, actor))


def write_monthly_csv(store: Store, actor: User | None, path: Path | str, today: date | None = None) -> Path:
    return _write(path, monthly_csv_rows(store, actor, today))


def export_all(store: Store, actor: User | None, folder: Path | str, today: date | None = None) -> list[Path]:
    """Write orders.csv and monthly_summary.csv into ``folder`` (created if needed)."""
    _require_su(store, actor)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    return [
        write_orders_csv(store, actor, folder / ORDERS_FILE),
        write_monthly_csv(store, actor, folder / MONTHLY_FILE, today),
    ]
