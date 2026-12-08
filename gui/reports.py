"""Financial reporting for bookstore super-users.

Pure functions over order dicts (no Qt, no store), shared by the Ask prompt
(:func:`financial_report`) and the Financials tab (:mod:`gui.financials`).

Two money figures are used, and they are not the same:

* ``total`` is the merchandise total after discounts and before tax (the
  older "total sales" figure, kept for the Ask assistant);
* :func:`order_revenue` is what the customer paid: the saved grand total
  (tax included), or ``total`` for orders saved before tax existed.
"""

from collections import Counter, defaultdict
from datetime import date

from .data import book_by_id

MONTHS = 12  # how many months the charts and the Ask report cover
PROMPT_DAYS = 31  # orders_by_day is cut to this many days in the model prompt


def order_revenue(order: dict) -> float:
    """What the customer paid for ``order`` (tax included)."""
    grand = order.get("grand_total")
    return float(grand if grand is not None else order.get("total", 0.0))


def order_month(order: dict) -> str:
    """'YYYY-MM' of the order's date."""
    return str(order["placed"])[:7]


def is_guest(order: dict) -> bool:
    return bool(order.get("guest", False))


def month_keys(today: date, count: int = MONTHS) -> list[str]:
    """The last ``count`` months up to and including today's, oldest first."""
    index = today.year * 12 + today.month - 1
    return [f"{(i // 12):04d}-{(i % 12) + 1:02d}" for i in range(index - count + 1, index + 1)]


def pct_change(new: float, old: float) -> float | None:
    """Percent change from ``old`` to ``new``; None when there is no earlier figure."""
    if not old:
        return None
    return round((new - old) / old * 100, 1)


def monthly_series(orders: list[dict], months: list[str]) -> list[dict]:
    """One row per month in ``months`` (empty months included), oldest first:
    ``{"month", "orders", "revenue", "change", "change_pct"}``. The first row's
    change is measured against the month before it, so it is not blank."""
    orders_n: Counter = Counter()
    revenue: defaultdict = defaultdict(float)
    for order in orders:
        key = order_month(order)
        orders_n[key] += 1
        revenue[key] += order_revenue(order)
    year, month = int(months[0][:4]), int(months[0][5:])
    prev_key = f"{year - 1:04d}-12" if month == 1 else f"{year:04d}-{month - 1:02d}"
    previous = round(revenue.get(prev_key, 0.0), 2)
    rows = []
    for key in months:
        value = round(revenue.get(key, 0.0), 2)
        rows.append({
            "month": key,
            "orders": orders_n.get(key, 0),
            "revenue": value,
            "change": round(value - previous, 2),
            "change_pct": pct_change(value, previous),
        })
        previous = value
    return rows


def revenue_by_book(orders: list[dict]) -> dict[int, dict]:
    """book id -> {"quantity", "revenue"}. An order's merchandise total is shared
    between its books in proportion to their list prices, so discounts are
    taken off every book fairly."""
    out: dict[int, dict] = {}
    for order in orders:
        books = [(i, book_by_id(i)) for i in order.get("book_ids", [])]
        books = [(i, b) for i, b in books if b is not None]
        if not books:
            continue
        weight = sum(b.price for _i, b in books) or 1.0
        merchandise = float(order.get("total", 0.0))
        for book_id, book in books:
            row = out.setdefault(book_id, {"quantity": 0, "revenue": 0.0})
            row["quantity"] += 1
            row["revenue"] += merchandise * book.price / weight
    return out


def top_books(orders: list[dict], limit: int = 5) -> list[dict]:
    rows = [
        {"title": book_by_id(i).title, "quantity": v["quantity"], "revenue": round(v["revenue"], 2)}
        for i, v in revenue_by_book(orders).items()
    ]
    rows.sort(key=lambda r: (-r["revenue"], r["title"]))
    return rows[:limit]


def revenue_by_category(orders: list[dict]) -> dict[str, dict]:
    totals: defaultdict = defaultdict(lambda: {"quantity": 0, "revenue": 0.0})
    for book_id, v in revenue_by_book(orders).items():
        row = totals[book_by_id(book_id).category]
        row["quantity"] += v["quantity"]
        row["revenue"] += v["revenue"]
    return dict(totals)


def top_categories(orders: list[dict], limit: int = 5) -> list[dict]:
    rows = [
        {"category": k, "quantity": v["quantity"], "revenue": round(v["revenue"], 2)}
        for k, v in revenue_by_category(orders).items()
    ]
    rows.sort(key=lambda r: (-r["revenue"], r["category"]))
    return rows[:limit]


def status_counts(orders: list[dict]) -> dict[str, int]:
    return dict(Counter(o.get("status", "processing") for o in orders))


def split_by_customer(orders: list[dict]) -> dict:
    """{"guest": {"orders", "revenue"}, "member": {...}}"""
    out = {"guest": {"orders": 0, "revenue": 0.0}, "member": {"orders": 0, "revenue": 0.0}}
    for order in orders:
        row = out["guest" if is_guest(order) else "member"]
        row["orders"] += 1
        row["revenue"] += order_revenue(order)
    for row in out.values():
        row["revenue"] = round(row["revenue"], 2)
    return out


def financial_report(
    orders: list[dict], users: list[dict], guest_orders: int = 0, today: date | None = None
) -> dict:
    """``orders`` holds every order, guest ones included; ``guest_orders`` is how many of them were guest orders.

    The first keys are the original report. The rest (monthly revenue and its
    month-over-month change, status counts, top books and categories by
    revenue, guest against member) are kept compact because the whole dict goes
    into the Ask prompt as JSON."""
    today = today or date.today()
    orders_by_day = Counter()
    book_sales = Counter()

    for order in orders:
        orders_by_day[order["placed"]] += 1
        book_sales.update(order.get("book_ids", []))

    top_selling = []

    for book_id, quantity in book_sales.most_common(5):
        book = book_by_id(book_id)
        if book is not None:
            top_selling.append({
                "title": book.title,
                "quantity": quantity,
            })

    monthly = monthly_series(orders, month_keys(today))
    this_month, last_month = monthly[-1], monthly[-2]
    revenue_total = round(sum(order_revenue(o) for o in orders), 2)

    return {
        "total_orders": len(orders),
        "guest_orders": guest_orders,
        "total_sales": round(
            sum(o.get("total", 0.0) for o in orders), 2
        ),
        "total_discounts": round(
            sum(o.get("discount_amount", 0.0) for o in orders), 2
        ),
        "total_tax": round(
            sum(o.get("tax_amount") or 0.0 for o in orders), 2
        ),
        "books_sold": sum(book_sales.values()),
        "orders_by_day": dict(sorted(orders_by_day.items())),
        "top_selling_books": top_selling,
        "vip_customers": sum(u.get("role") == "VC" for u in users),
        "registered_customers": sum(u.get("role") == "RC" for u in users),
        # --- richer figures for the Financials tab and the Ask assistant ---
        "total_revenue_with_tax": revenue_total,
        "average_order_value": round(revenue_total / len(orders), 2) if orders else 0.0,
        "this_month": {"month": this_month["month"], "orders": this_month["orders"], "revenue": this_month["revenue"]},
        "last_month": {"month": last_month["month"], "orders": last_month["orders"], "revenue": last_month["revenue"]},
        "month_over_month_pct": this_month["change_pct"],
        "monthly_revenue": [
            {"month": m["month"], "orders": m["orders"], "revenue": m["revenue"], "change_pct": m["change_pct"]}
            for m in monthly
        ],
        "status_counts": status_counts(orders),
        "top_books_by_revenue": top_books(orders),
        "top_categories_by_revenue": top_categories(orders),
        "guest_vs_member": split_by_customer(orders),
    }


def prompt_report(report: dict) -> dict:
    """``report`` trimmed for the model prompt: only the last month of daily counts."""
    days = report.get("orders_by_day")
    if isinstance(days, dict) and len(days) > PROMPT_DAYS:
        report = {**report, "orders_by_day": dict(list(days.items())[-PROMPT_DAYS:])}
    return report
