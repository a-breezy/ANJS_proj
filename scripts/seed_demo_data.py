"""Fill the store with demo customers, orders and reviews, so the Financials tab
and the Ask assistant have something to show. Run from the project root.

    .venv/bin/python scripts/seed_demo_data.py                 # add demo data to the normal store
    .venv/bin/python scripts/seed_demo_data.py --remove        # delete exactly the demo data again
    .venv/bin/python scripts/seed_demo_data.py --store PATH    # use another store.json

What it makes (all tagged ``"demo": true``):

* about 35 customers (``@example.com`` emails; RC and VC, decided by the same
  promotion rule the app uses) that all share one demo password;
* about 460 orders over the last 12 months, a quarter of them guest orders,
  with a seasonal pattern and a rising trend, priced with ``checkout.quote`` so
  discounts and tax match the app;
* statuses that depend on age (old orders delivered, recent ones processing,
  ready to ship or shipped);
* some reviews, so the To-Order and No-Order lists have books.

It refuses to run while demo data is already there (use ``--remove`` first),
and copies the store to ``store.json.bak-<timestamp>`` before changing it.
Everything is written in one ``Store.update`` call.
"""
from __future__ import annotations

import argparse
import random
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gui import auth, data, reports  # noqa: E402
from gui.checkout import quote  # noqa: E402
from gui.store import STATUS_PROGRESS, Store, default_path  # noqa: E402

DEMO_PASSWORD = "DemoPass123"
RNG_SEED = 322
LOYAL = 11  # customers who order often (they become VIPs)
OCCASIONAL = 24  # customers with one to three orders
TOTAL_ORDERS = 460
GUEST_SHARE = 0.26

FIRST = ["Ava", "Liam", "Noah", "Emma", "Mia", "Lucas", "Zoe", "Ethan", "Nora", "Omar", "Priya", "Mateo",
         "Hana", "Ivan", "Lena", "Kofi", "Sofia", "Jonah", "Amara", "Diego", "Ruth", "Tariq", "Elena", "Felix"]
LAST = ["Rivera", "Chen", "Okafor", "Novak", "Haddad", "Silva", "Kim", "Lopez", "Ivanov", "Nguyen", "Brown",
        "Singh", "Garcia", "Cohen", "Mensah", "Petrov", "Sato", "Dubois", "Khan", "Moreau"]
# Billing ZIPs with a sales-tax rate (see gui/tax.py), and a few without.
TAXED_ZIPS = [("10001", "New York", "NY"), ("94103", "San Francisco", "CA"), ("60601", "Chicago", "IL"),
              ("77001", "Houston", "TX"), ("02108", "Boston", "MA"), ("98101", "Seattle", "WA"),
              ("33101", "Miami", "FL"), ("19103", "Philadelphia", "PA"), ("30301", "Atlanta", "GA"),
              ("80202", "Denver", "CO")]
UNTAXED_ZIPS = [("97201", "Portland", "OR"), ("59601", "Helena", "MT"), ("03301", "Concord", "NH"),
                ("19901", "Dover", "DE"), ("00601", "Adjuntas", "PR")]
# Month-of-year demand: a back-to-school bump in Aug/Sep and a big December.
SEASON = {1: 0.85, 2: 0.8, 3: 0.85, 4: 0.85, 5: 0.9, 6: 0.95, 7: 0.9, 8: 1.15, 9: 1.2, 10: 1.0, 11: 1.25, 12: 1.55}
COMMENTS = {
    5: ["Couldn't put it down.", "A classic for a reason.", "Beautifully written, worth every page."],
    4: ["Very good, a few slow chapters.", "Enjoyed it a lot.", "Solid and rewarding."],
    3: ["Fine, not my favourite.", "Interesting but uneven."],
    2: ["Hard going. I gave up halfway.", "Not what I expected."],
    1: ["Could not finish it.", "A big disappointment."],
}


def is_demo(record: dict) -> bool:
    return bool(record.get("demo"))


def has_demo_data(data_: dict) -> bool:
    return (
        any(is_demo(u) for u in data_["users"].values())
        or any(is_demo(o) for orders in data_["orders"].values() for o in orders)
        or any(is_demo(o) for o in data_["guest_orders"])
        or any(is_demo(r) for reviews in data_["reviews"].values() for r in reviews)
    )


# --------------------------------------------------------------------------
# Building the demo data (pure: nothing is saved here)
# --------------------------------------------------------------------------
def _address(rng: random.Random, name: str, place: tuple[str, str, str]) -> dict:
    zip_code, city, state = place
    return {"name": name, "line1": f"{rng.randint(10, 999)} {rng.choice(['Maple', 'Oak', 'Elm', 'Cedar', 'Pine', 'Lake'])} St",
            "line2": "", "city": city, "state": state, "zip": zip_code}


def _card(rng: random.Random, name: str) -> dict:
    return {"cardholder": name, "brand": rng.choice(["Visa", "Mastercard", "Amex"]), "last4": f"{rng.randint(0, 9999):04d}",
            "exp_month": rng.randint(1, 12), "exp_year": 2028 + rng.randint(0, 3)}


def _customers(rng: random.Random, password: str) -> list[dict]:
    """Registered through ``auth.register`` (so the hashing is the app's own) into a
    scratch store; the finished records are then copied into the real one."""
    names = [f"{f} {l}" for f in FIRST for l in LAST]
    rng.shuffle(names)
    names = names[: LOYAL + OCCASIONAL]
    records = []
    with tempfile.TemporaryDirectory() as scratch:
        sandbox = Store(Path(scratch) / "store.json")
        for name in names:
            email = f"{name.lower().replace(' ', '.')}@example.com"
            auth.register(sandbox, name, email, password)
            record = sandbox.get_user(email)
            place = rng.choice(TAXED_ZIPS if rng.random() < 0.8 else UNTAXED_ZIPS)
            address = _address(rng, name, place)
            record.update({"demo": True, "shipping_address": address, "billing_address": address,
                           "payment_card": _card(rng, name)})
            records.append(record)
    return records


def _month_weights(months: list[str], today: date) -> list[float]:
    """Relative order volume per month: season x a rising trend (0.75 to 1.25), and a part month at the end."""
    weights = []
    for i, key in enumerate(months):
        year, month = int(key[:4]), int(key[5:])
        weight = SEASON[month] * (0.75 + 0.5 * i / (len(months) - 1))
        if key == months[-1]:
            weight *= max(today.day, 3) / 30
        weights.append(weight)
    return weights


def _order_dates(rng: random.Random, today: date, count: int) -> list[date]:
    months = reports.month_keys(today)
    weights = _month_weights(months, today)
    per_month = [0] * len(months)
    for _ in range(count):
        per_month[rng.choices(range(len(months)), weights)[0]] += 1
    dates = []
    for key, n in zip(months, per_month):
        first = date(int(key[:4]), int(key[5:]), 1)
        last = today if key == months[-1] else (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        for _ in range(n):
            dates.append(first + timedelta(days=rng.randint(0, (last - first).days)))
    dates.sort()
    return dates


def _book_weights(day: date, today: date) -> list[float]:
    """Popularity (catalogue order is bestsellers first) x seasonal and trending categories."""
    books = data.BOOKS
    progress = (day - (today - timedelta(days=365))).days / 365
    weights = []
    for rank, book in enumerate(books):
        weight = 1.0 / (rank + 6) ** 0.8
        if book.category == "Textbooks" and day.month in (8, 9, 1):
            weight *= 4
        elif book.category == "Children's" and day.month in (11, 12):
            weight *= 2.5
        elif book.category == "Sci-fi & fantasy":
            weight *= 0.6 + 1.0 * progress  # trending up
        elif book.category == "Poetry & drama":
            weight *= 1.6 - 1.0 * progress  # trending down
        weights.append(max(weight, 0.001))
    return weights


def _status(rng: random.Random, age: int) -> str:
    roll = rng.random()
    if age > 21:
        return "delivered"
    if age > 12:
        return "delivered" if roll < 0.85 else "shipped"
    if age > 6:
        return "delivered" if roll < 0.2 else "shipped" if roll < 0.8 else "ready to ship"
    if age > 2:
        return "shipped" if roll < 0.3 else "ready to ship" if roll < 0.75 else "processing"
    return "processing" if roll < 0.75 else "ready to ship"


def build(first_number: int, today: date, rng: random.Random, password: str = DEMO_PASSWORD) -> dict:
    """The demo records, ready to merge: users, orders (by email), guest_orders, reviews, next_order."""
    customers = _customers(rng, password)
    loyal, occasional = customers[:LOYAL], customers[LOYAL:]
    dates = _order_dates(rng, today, TOTAL_ORDERS)
    slots = list(range(len(dates)))
    guest_slots = set(rng.sample(slots, int(len(slots) * GUEST_SHARE)))
    member_slots = [i for i in slots if i not in guest_slots]
    owner: dict[int, dict] = {}
    for customer in occasional:
        for i in rng.sample([s for s in member_slots if s not in owner], rng.randint(1, 3)):
            owner[i] = customer
    pull = [rng.uniform(0.5, 2.0) for _ in loyal]
    for i in member_slots:
        if i not in owner:
            owner[i] = rng.choices(loyal, pull)[0]
    # A few guest buyers later made an account (same email), so "guest conversion" has a story.
    guest_emails = [f"guest{n:02d}@example.com" for n in range(1, 41)]
    guest_emails[:5] = [c["email"] for c in occasional[:5]]

    users = {c["email"]: c for c in customers}
    for c in customers:
        c.update({"purchase_count": 0, "total_spent": 0.0})
    orders: dict[str, list] = {}
    guest_orders: list[dict] = []
    bought: dict[int, set] = {}
    number = first_number
    for i, day in enumerate(dates):  # in date order, like the app would have seen them
        guest = i in guest_slots
        customer = None if guest else owner[i]
        books = _pick_books(rng, day, today)
        if guest:
            email = rng.choice(guest_emails)
            name = email.split("@")[0].title()
            place = rng.choice(TAXED_ZIPS if rng.random() < 0.75 else UNTAXED_ZIPS)
            billing = shipping = _address(rng, name, place)
            role = "VS"
        else:
            billing, shipping = customer["billing_address"], customer["shipping_address"]
            role = customer["role"]
        priced = quote(books, role, billing["zip"])
        status = _status(rng, (today - day).days)
        order = {
            "number": number,
            "placed": day.isoformat(),
            "status": status,
            "progress": STATUS_PROGRESS[status],
            "book_ids": [b.id for b in books],
            "total": float(priced.taxable),
            "discount_amount": float(priced.discount),
            "subtotal": float(priced.subtotal),
            "tax_rate": float(priced.tax_rate) if priced.tax_rate is not None else None,
            "tax_amount": float(priced.tax_amount),
            "tax_note": priced.tax_note,
            "grand_total": float(priced.grand_total),
            "shipping_address": shipping,
            "billing_address": billing,
            "payment_card": customer["payment_card"] if customer else _card(rng, billing["name"]),
            "demo": True,
        }
        number += 1
        if guest:
            order.update({"guest": True, "contact_email": email})
            guest_orders.append(order)
            continue
        orders.setdefault(customer["email"], []).append(order)
        for b in books:
            bought.setdefault(b.id, set()).add(customer["email"])
        # The same bookkeeping and promotion rule as Store.add_order.
        customer["purchase_count"] += 1
        customer["total_spent"] = round(customer["total_spent"] + order["total"], 2)
        if customer["role"] == "RC" and (customer["purchase_count"] > 3 or customer["total_spent"] > 200):
            customer["role"] = "VC"
    return {
        "users": users,
        "orders": orders,
        "guest_orders": guest_orders,
        "reviews": _reviews(rng, users, bought, today),
        "next_order": number,
    }


def _pick_books(rng: random.Random, day: date, today: date) -> list:
    count = rng.choices([1, 2, 3, 4], [0.38, 0.32, 0.2, 0.1])[0]
    weights = _book_weights(day, today)
    chosen: list = []
    while len(chosen) < min(count, len(data.BOOKS)):
        book = rng.choices(data.BOOKS, weights)[0]
        if book not in chosen:
            chosen.append(book)
    return chosen


def _review(rng: random.Random, user: dict, stars: int, today: date) -> dict:
    return {
        "author_name": user["name"], "author_email": user["email"], "stars": stars,
        "comment": rng.choice(COMMENTS[stars]), "verified_buyer": True, "weight": 2.0,
        "placed": (today - timedelta(days=rng.randint(1, 120))).isoformat(), "demo": True,
    }


def _reviews(rng: random.Random, users: dict, bought: dict[int, set], today: date) -> dict[str, list]:
    """Verified reviews from real buyers: a few books on the To-Order list (avg above 4),
    two on the No-Order list (avg below 2) and some in between (3 reviews or fewer)."""
    ranked = sorted(bought, key=lambda b: (-len(bought[b]), b))
    to_order = [b for b in ranked if len(bought[b]) >= 5][:3]
    rest = [b for b in ranked if b not in to_order and len(bought[b]) >= 4]
    no_order = rest[len(rest) // 2: len(rest) // 2 + 2]
    reviews: dict[str, list] = {}

    def add(book_id: int, stars_list: list[int]) -> None:
        buyers = sorted(bought[book_id])
        for email, stars in zip(rng.sample(buyers, len(stars_list)), stars_list):
            reviews.setdefault(str(book_id), []).append(_review(rng, users[email], stars, today))

    for book_id in to_order:
        add(book_id, [5, 5, 4, 5, 4])
    for book_id in no_order:
        add(book_id, [1, 2, 1, 2])
    others = [b for b in ranked if b not in to_order and b not in no_order and len(bought[b]) >= 3]
    for book_id in rng.sample(others, min(6, len(others))):
        add(book_id, [rng.choice([3, 4, 5]) for _ in range(rng.randint(1, 3))])
    return reviews


# --------------------------------------------------------------------------
# Applying and removing
# --------------------------------------------------------------------------
def seed(store: Store, today: date | None = None, rng_seed: int = RNG_SEED, password: str = DEMO_PASSWORD) -> dict:
    """Add the demo data in one ``store.update``. Raises RuntimeError if demo data is already there
    (or an email is already taken) and nothing is changed. Returns a small summary."""
    today = today or date.today()
    rng = random.Random(rng_seed)
    summary: dict = {}

    def apply(store_data: dict) -> None:
        if has_demo_data(store_data):
            raise RuntimeError("Demo data is already in this store. Run with --remove first.")
        built = build(store_data["next_order"], today, rng, password)
        taken = sorted(set(built["users"]) & set(store_data["users"]))
        if taken:
            raise RuntimeError(f"These emails already belong to real accounts: {', '.join(taken[:3])}.")
        store_data["users"].update(built["users"])
        for email, orders in built["orders"].items():
            store_data["orders"].setdefault(email, []).extend(orders)
        store_data["guest_orders"].extend(built["guest_orders"])
        for book_id, reviews in built["reviews"].items():
            store_data["reviews"].setdefault(book_id, []).extend(reviews)
        store_data["next_order"] = built["next_order"]
        summary.update(
            customers=len(built["users"]),
            vip=sum(u["role"] == "VC" for u in built["users"].values()),
            member_orders=sum(len(o) for o in built["orders"].values()),
            guest_orders=len(built["guest_orders"]),
            reviews=sum(len(r) for r in built["reviews"].values()),
        )

    store.update(apply)
    return summary


def remove(store: Store) -> dict:
    """Delete exactly the records tagged ``"demo"``, in one ``store.update``."""
    summary: dict = {}

    def apply(store_data: dict) -> None:
        users = [e for e, u in store_data["users"].items() if is_demo(u)]
        for email in users:
            del store_data["users"][email]
        numbers, member_orders = [], 0
        for email in list(store_data["orders"]):
            kept = []
            for order in store_data["orders"][email]:
                if is_demo(order):
                    numbers.append(order["number"])
                    member_orders += 1
                else:
                    kept.append(order)
            if kept:
                store_data["orders"][email] = kept
            else:
                del store_data["orders"][email]
        guests = [o for o in store_data["guest_orders"] if is_demo(o)]
        numbers += [o["number"] for o in guests]
        store_data["guest_orders"] = [o for o in store_data["guest_orders"] if not is_demo(o)]
        reviews = 0
        for book_id in list(store_data["reviews"]):
            kept = [r for r in store_data["reviews"][book_id] if not is_demo(r)]
            reviews += len(store_data["reviews"][book_id]) - len(kept)
            if kept:
                store_data["reviews"][book_id] = kept
            else:
                del store_data["reviews"][book_id]
        # Hand the order numbers back when the demo orders were the newest ones.
        if numbers and max(numbers) == store_data["next_order"] - 1:
            store_data["next_order"] = min(numbers)
        summary.update(customers=len(users), member_orders=member_orders, guest_orders=len(guests), reviews=reviews)

    store.update(apply)
    return summary


def backup(path: Path) -> Path | None:
    """Copy the store file to ``store.json.bak-<timestamp>`` (None if there is no file yet)."""
    if not path.is_file():
        return None
    target = path.with_name(f"{path.name}.bak-{datetime.now():%Y%m%d-%H%M%S}")
    shutil.copy2(path, target)
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Add (or remove) demo customers, orders and reviews.")
    parser.add_argument("--remove", action="store_true", help="delete the demo data instead of adding it")
    parser.add_argument("--store", type=Path, default=None, help="store file (default: the app's own store.json)")
    args = parser.parse_args(argv)
    path = args.store or default_path()
    store = Store(path)
    saved = backup(path)
    if saved:
        print(f"Backed up the store to {saved}")
    try:
        if args.remove:
            done = remove(store)
            print(f"Removed {done['customers']} customers, {done['member_orders']} member orders, "
                  f"{done['guest_orders']} guest orders and {done['reviews']} reviews.")
        else:
            done = seed(store)
            print(f"Added {done['customers']} customers ({done['vip']} VIP), {done['member_orders']} member orders, "
                  f"{done['guest_orders']} guest orders and {done['reviews']} reviews to {path}.")
            print(f"Every demo customer's password is: {DEMO_PASSWORD}")
            print("Undo it with: scripts/seed_demo_data.py --remove")
    except RuntimeError as error:
        print(error)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
