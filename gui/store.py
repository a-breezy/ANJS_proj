"""Local JSON store for accounts and orders - a STAND-IN for the real backend.

Everything is kept in one JSON file (``.data/store.json`` at the repo root by
default, or ``$ANJS_DATA_DIR/store.json``). It starts empty: there are no users
until someone signs up. Swapping in the real database later only means
re-implementing the methods of :class:`Store`.
"""
from __future__ import annotations

import copy
import math
import json
import os
from decimal import Decimal, InvalidOperation
from typing import Callable
from datetime import date
from pathlib import Path
from .billing import ADDRESS_FIELDS
from .checkout import quote
from .data import book_by_id

DEFAULT_DIR = Path(__file__).resolve().parents[1] / ".data"
FIRST_ORDER_NUMBER = 1001
VALID_ROLES = {"RC", "VC", "SU"}  # "VS" (visitor) is never stored
# Fulfilment flow of an order, with the ``progress`` shown to the customer at each step.
# New orders start at "processing"; an unknown (older) status counts as "processing".
STATUS_FLOW = ("processing", "ready to ship", "shipped", "delivered")
STATUS_PROGRESS = {"processing": 0.15, "ready to ship": 0.45, "shipped": 0.75, "delivered": 1.0}


def default_path() -> Path:
    return Path(os.environ.get("ANJS_DATA_DIR", DEFAULT_DIR)) / "store.json"


class Store:
    """JSON-file store. Every public method re-reads the file if another
    Store object (or script) changed it, and every write goes through
    :meth:`update`, so two Store objects never overwrite each other's data."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else default_path()
        self._data = self._load()
        self._stamp = self._file_stamp()
        self._migrate_balances()

    def _migrate_balances(self) -> None:
        """Backfill only missing RC/VC balances using the new atomic update API."""
        self._reload_if_changed()
        if not any(
            user.get("role", "RC") in ("RC", "VC") and "balance" not in user
            for user in self._data["users"].values()
        ):
            return

        def backfill(data: dict) -> None:
            for user in data["users"].values():
                if user.get("role", "RC") in ("RC", "VC"):
                    user.setdefault("balance", 0.0)

        self.update(backfill)

    def _file_stamp(self) -> tuple[int, int] | None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        data.setdefault("users", {})
        data.setdefault("orders", {})
        data.setdefault("next_order", FIRST_ORDER_NUMBER)
        data.setdefault("reviews", {})
        data.setdefault("guest_orders", [])
        return data

    def _reload_if_changed(self) -> None:
        stamp = self._file_stamp()
        if stamp != self._stamp:
            self._data = self._load()
            self._stamp = stamp

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        tmp.replace(self.path)  # atomic on POSIX and Windows
        self._stamp = self._file_stamp()

    def update(self, fn: Callable[[dict], object]):
        """Reload, apply ``fn(data)``, save, and return ``fn``'s result.

        If ``fn`` raises, nothing is saved."""
        self._reload_if_changed()
        try:
            result = fn(self._data)
        except BaseException:
            self._data = self._load()  # drop any half-applied changes
            raise
        self._save()
        return result

    # --- users ------------------------------------------------------------
    def get_user(self, email: str) -> dict | None:
        """A copy of the account record (use update_user to change it)."""
        self._reload_if_changed()
        record = self._data["users"].get(email.strip().lower())
        return copy.deepcopy(record) if record is not None else None

    def list_users(self) -> list[dict]:
        self._reload_if_changed()
        return copy.deepcopy(list(self._data["users"].values()))

    def update_user(self, email: str, fn: Callable[[dict], object]):
        """Apply ``fn(record)`` to an existing account and save. Returns
        ``fn``'s result; raises ValueError if the account does not exist."""
        key = email.strip().lower()

        def apply(data: dict):
            record = data["users"].get(key)
            if record is None:
                raise ValueError("Account not found.")
            return fn(record)

        return self.update(apply)

    def add_user(self, record: dict) -> None:
        email = record["email"].strip().lower()
        role = record.get("role", "RC")
        if role not in VALID_ROLES:
            raise ValueError(f"Invalid role: {role!r}")

        def add(data: dict) -> None:
            if email in data["users"]:
                raise KeyError(email)
            data["users"][email] = {
                "shipping_address": "",
                "purchase_count": 0,
                "total_spent": 0.0,
                **record,
                "email": email,
                "role": role,
            }
            if role in ("RC", "VC"):
                data["users"][email]["balance"] = 0.0

        self.update(add)

    def set_role(self, email: str, role: str) -> None:
        """Change an existing account's role (RC, VC or SU) and save."""
        if role not in VALID_ROLES:
            raise ValueError(f"Invalid role: {role!r}")
        self.update_user(email, lambda record: record.__setitem__("role", role))

    def deposit_funds(self, email: str, amount: float | str) -> float:
        """Allow an active RC/VC customer with a saved card to add funds."""
        if isinstance(amount, bool):
            raise ValueError("Enter a valid deposit amount in dollars and cents.")
        try:
            deposit = Decimal(str(amount))
            cents = Decimal("0.01")
            if (not deposit.is_finite() or deposit <= 0
                    or deposit != deposit.quantize(cents)):
                raise ValueError("Enter a positive deposit with at most two decimal places.")
        except (InvalidOperation, OverflowError, TypeError) as exc:
            raise ValueError("Enter a valid deposit amount in dollars and cents.") from exc

        def apply(record: dict) -> float:
            if record.get("role", "RC") not in ("RC", "VC"):
                raise PermissionError("Only customer accounts (RC/VC) hold a store balance.")
            if record.get("suspended", False) or float(record.get("balance", 0.0)) < 0:
                raise ValueError("Account is suspended. Ask a Super-User (SU) to reactivate it.")
            if not record.get("payment_card"):
                raise ValueError("Save a valid credit card in your profile before depositing funds.")
            try:
                balance = Decimal(str(record.get("balance", 0.0)))
                new_balance = (balance + deposit).quantize(cents)
                if not new_balance.is_finite():
                    raise InvalidOperation
            except (InvalidOperation, OverflowError, TypeError) as exc:
                raise ValueError("Invalid stored account balance.") from exc
            record["balance"] = float(new_balance)
            return float(new_balance)

        return self.update_user(email, apply)

    def deposit_funds(self, email: str, amount: float | str) -> float:
        """Allow an active RC/VC customer with a saved card to add funds."""
        if isinstance(amount, bool):
            raise ValueError("Enter a valid deposit amount in dollars and cents.")
        try:
            deposit = Decimal(str(amount))
            cents = Decimal("0.01")
            if (not deposit.is_finite() or deposit <= 0
                    or deposit != deposit.quantize(cents)):
                raise ValueError("Enter a positive deposit with at most two decimal places.")
        except (InvalidOperation, OverflowError, TypeError) as exc:
            raise ValueError("Enter a valid deposit amount in dollars and cents.") from exc

        def apply(record: dict) -> float:
            if record.get("role", "RC") not in ("RC", "VC"):
                raise PermissionError("Only customer accounts (RC/VC) hold a store balance.")
            if record.get("suspended", False) or float(record.get("balance", 0.0)) < 0:
                raise ValueError("Account is suspended. Ask a Super-User (SU) to reactivate it.")
            if not record.get("payment_card"):
                raise ValueError("Save a valid credit card before depositing funds.")
            try:
                balance = Decimal(str(record.get("balance", 0.0)))
                new_balance = (balance + deposit).quantize(cents)
                if not new_balance.is_finite():
                    raise InvalidOperation
            except (InvalidOperation, OverflowError, TypeError) as exc:
                raise ValueError("Invalid stored account balance.") from exc
            record["balance"] = float(new_balance)
            return float(new_balance)

        return self.update_user(email, apply)
    
    def reactivate_with_deposit(
        self, admin_email: str, email: str, amount: float | str
    ) -> float:
        """Authorized SU deposit; atomically unsuspend only above $0."""
        if isinstance(amount, bool):
            raise ValueError("Enter a valid deposit amount in dollars and cents.")
        try:
            deposit = Decimal(str(amount))
            cents = Decimal("0.01")
            if (not deposit.is_finite() or deposit <= 0
                    or deposit != deposit.quantize(cents)):
                raise ValueError("Enter a positive deposit with at most two decimal places.")
        except (InvalidOperation, OverflowError, TypeError) as exc:
            raise ValueError("Enter a valid deposit amount in dollars and cents.") from exc

        admin_key = admin_email.strip().lower()
        customer_key = email.strip().lower()

        def apply(data: dict) -> float:
            admin = data["users"].get(admin_key)
            if admin is None or admin.get("role") != "SU" or admin.get("suspended", False):
                raise PermissionError("Only an active Super-User (SU) can reactivate accounts.")
            customer = data["users"].get(customer_key)
            if customer is None or customer.get("role", "RC") not in ("RC", "VC"):
                raise ValueError("Customer account not found.")
            if not customer.get("suspended", False):
                raise ValueError("This account is not suspended.")
            try:
                balance = Decimal(str(customer.get("balance", 0.0)))
                new_balance = (balance + deposit).quantize(cents)
                if not new_balance.is_finite():
                    raise InvalidOperation
            except (InvalidOperation, OverflowError, TypeError) as exc:
                raise ValueError("Invalid stored account balance.") from exc
            if new_balance <= 0:
                raise ValueError("Deposit rejected: the resulting balance must be above $0.00.")
            customer["balance"] = float(new_balance)
            customer["suspended"] = False
            customer["warnings"] = 0
            return float(new_balance)

        return self.update(apply)

    # --- profile: addresses, saved card, AI preferences ----------------------
    # Validate with gui.billing before saving. payment_card is only ever the
    # safe summary from billing.clean_card (never a full number or CVV).
    PROFILE_KEYS = ("shipping_address", "billing_address", "payment_card", "llm_prefs")

    def get_profile(self, email: str) -> dict:
        """{"shipping_address", "billing_address", "payment_card": dict | None,
        "llm_prefs": dict}. Raises ValueError if the account does not exist."""
        record = self.get_user(email)
        if record is None:
            raise ValueError("Account not found.")
        profile = {key: record.get(key) or None for key in self.PROFILE_KEYS}
        profile["llm_prefs"] = profile["llm_prefs"] or {}
        return profile

    def update_profile(self, email: str, **fields) -> None:
        """Set any of PROFILE_KEYS; passing None clears that field."""
        unknown = set(fields) - set(self.PROFILE_KEYS)
        if unknown:
            raise KeyError(f"Not profile fields: {sorted(unknown)}")
        card = fields.get("payment_card")
        if card and set(card) - {"cardholder", "brand", "last4", "exp_month", "exp_year"}:
            raise ValueError("Only a card summary may be stored (see billing.clean_card).")

        def apply(record: dict) -> None:
            for key, value in fields.items():
                if value is None:
                    record.pop(key, None)
                else:
                    record[key] = copy.deepcopy(value)

        self.update_user(email, apply)

    def change_email(self, old: str, new: str) -> None:
        """Move an account (and its orders and reviews) to a new email.
        Raises ValueError if the old account is missing or the new one exists."""
        old_key, new_key = old.strip().lower(), new.strip().lower()

        def move(data: dict) -> None:
            if old_key not in data["users"]:
                raise ValueError("Account not found.")
            if new_key == old_key:
                return
            if new_key in data["users"]:
                raise ValueError("An account with that email already exists.")
            record = data["users"].pop(old_key)
            record["email"] = new_key
            data["users"][new_key] = record
            if old_key in data["orders"]:
                data["orders"][new_key] = data["orders"].pop(old_key)
            for reviews in data["reviews"].values():
                for review in reviews:
                    if review.get("author_email") == old_key:
                        review["author_email"] = new_key

        self.update(move)

    def add_face_template(self, email: str, features: list[float]) -> None:
        """Save one face scan for an existing account."""
        if len(features) != 128 or not all(math.isfinite(x) for x in features):
            raise ValueError("Invalid face features.")

        def add(record: dict) -> None:
            templates = record.setdefault("face_templates", [])
            if len(templates) >= 4:
                raise ValueError("This account already has 4 face scans.")
            templates.append([float(x) for x in features])

        self.update_user(email, add)

    def set_face_templates(self, email: str, templates: list[list[float]]) -> None:
        """Replace an account's face scans with a new set, in one atomic write."""
        if not 1 <= len(templates) <= 4:
            raise ValueError("You need between 1 and 4 face scans.")
        for features in templates:
            if len(features) != 128 or not all(
                isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)
                for x in features
            ):
                raise ValueError("Invalid face features.")
        clean = [[float(x) for x in features] for features in templates]

        def replace(record: dict) -> None:
            record["face_templates"] = clean

        self.update_user(email, replace)

    def remove_face_templates(self, email: str) -> None:
        """Remove saved face scans from an account."""
        self.update_user(email, lambda record: record.pop("face_templates", None))

    def enrolled_face_accounts(self) -> list[dict]:
        """Find accounts that have face scans saved."""
        return [
            {
                "name": record["name"],
                "email": record["email"],
                "role": record.get("role", "RC"),
                "face_templates": record["face_templates"],
            }
            for record in self.list_users()
            if record.get("face_templates")
        ]

    # --- reviews and taboo words -------------------------------------------
    def get_reviews(self, book_id: int) -> list[dict]:
        self._reload_if_changed()
        return copy.deepcopy(self._data["reviews"].get(str(book_id), []))

    def review_book_ids(self) -> list[int]:
        """Ids of every book that has at least one review."""
        self._reload_if_changed()
        return [int(k) for k, v in self._data["reviews"].items() if v]

    def add_review(self, book_id: int, entry: dict) -> None:
        """Save a review. A signed-in author (non-empty ``author_email``) has
        one review per book: a new one replaces their earlier one."""
        email = entry.get("author_email", "")

        def add(data: dict) -> None:
            reviews = data["reviews"].setdefault(str(book_id), [])
            if email:
                reviews[:] = [r for r in reviews if r.get("author_email") != email]
            reviews.append(entry)

        self.update(add)

    def get_taboo_words(self) -> list[str] | None:
        """The taboo list, or None if it has never been initialised."""
        self._reload_if_changed()
        words = self._data.get("taboo_words")
        return None if words is None else list(words)

    def set_taboo_words(self, words: list[str]) -> None:
        self.update(lambda data: data.__setitem__("taboo_words", list(words)))

    # --- orders -----------------------------------------------------------
    def orders_for(self, email: str) -> list[dict]:
        self._reload_if_changed()
        return copy.deepcopy(self._data["orders"].get(email.strip().lower(), []))

    def financial_summary(self) -> dict:
        """Bookstore-wide figures for super-users (see gui/reports.py)."""
        from .reports import financial_report

        self._reload_if_changed()
        orders = [
            order
            for customer_orders in self._data["orders"].values()
            for order in customer_orders
        ]
        guest_orders = self._data["guest_orders"]
        users = list(self._data["users"].values())
        return copy.deepcopy(financial_report(orders + guest_orders, users, len(guest_orders)))

    def all_orders(self) -> list[dict]:
        """Every order, members' and guests', as copies in placed order. Each has
        ``customer_email``, ``customer_name`` and ``guest`` added (see gui/financials.py)."""
        self._reload_if_changed()
        rows = []
        for email, customer_orders in self._data["orders"].items():
            name = (self._data["users"].get(email) or {}).get("name", "")
            for order in customer_orders:
                rows.append({**copy.deepcopy(order), "customer_email": email, "customer_name": name, "guest": False})
        for order in self._data["guest_orders"]:
            rows.append({
                **copy.deepcopy(order),
                "customer_email": order.get("contact_email", ""),
                "customer_name": "",
                "guest": True,
            })
        rows.sort(key=lambda o: o["number"])
        return rows

    def advance_order_status(self, numbers: list[int], to: str | None = None) -> list[int]:
        """Move orders (members' or guests') forward in STATUS_FLOW, in one write.

        Without ``to`` each order goes one step on; with ``to`` it goes to that
        status (never backwards). Orders already at or past the target are left
        alone. ``progress`` is set to match, so customers' tracking stays right.
        Returns the numbers that changed; unknown order numbers are ignored."""
        if to is not None and to not in STATUS_FLOW:
            raise ValueError(f"Unknown status {to!r}.")
        wanted = set(numbers)

        def advance(data: dict) -> list[int]:
            changed = []
            every = [o for orders in data["orders"].values() for o in orders] + data["guest_orders"]
            for order in every:
                if order["number"] not in wanted:
                    continue
                now = STATUS_FLOW.index(order["status"]) if order.get("status") in STATUS_FLOW else 0
                target = STATUS_FLOW.index(to) if to else min(now + 1, len(STATUS_FLOW) - 1)
                if target > now:
                    order["status"] = STATUS_FLOW[target]
                    order["progress"] = STATUS_PROGRESS[STATUS_FLOW[target]]
                    changed.append(order["number"])
            return changed

        return self.update(advance)

    def add_order(self, email: str, book_ids: list[int], checkout: dict | None = None) -> dict:
        """Place an order. ``checkout`` (optional) holds ``shipping_address``,
        ``billing_address`` and ``payment_card`` (a clean_card summary); the
        billing ZIP then sets the sales tax. The full card number is never
        accepted: only the summary keys are kept."""
        books = [b for b in map(book_by_id, book_ids) if b is not None]
        key = email.strip().lower()
        checkout = checkout or {}
        card = checkout.get("payment_card")
        if card and set(card) - CARD_SUMMARY_KEYS:
            raise ValueError("Only a card summary may be stored (see billing.clean_card).")

        def place(data: dict) -> dict:
            user = data["users"].get(key)
            if user is not None and user.get("suspended", False):
                raise ValueError("Account suspended. Contact a Super-User (SU) to reactivate.")
            role = user["role"] if user else "RC"
            billing = checkout.get("billing_address")
            priced = quote(
                books, role, (billing or {}).get("zip", ""),
                checkout.get("shipping_method", "standard"),
            )
            final_total = float(priced.taxable)  # merchandise total, before tax

            order = {
                "number": data["next_order"],
                "placed": date.today().isoformat(),
                "status": "processing",
                "progress": 0.15,
                "book_ids": list(book_ids),
                "total": final_total,
                "discount_amount": float(priced.discount),
                "overdraft_fine": 0.0,
            }
            if checkout:
                order.update({
                    "subtotal": float(priced.subtotal),
                    "tax_rate": float(priced.tax_rate) if priced.tax_rate is not None else None,
                    "tax_amount": float(priced.tax_amount),
                    "tax_note": priced.tax_note,
                    "grand_total": float(priced.grand_total),
                    "shipping_method": priced.shipping_method,
                    "shipping_fee": float(priced.shipping_fee),
                    "shipping_address": _pick(checkout.get("shipping_address"), ADDRESS_FIELDS),
                    "billing_address": _pick(billing, ADDRESS_FIELDS),
                    "payment_card": _pick(card, CARD_SUMMARY_KEYS),
                })
            # In the detailed checkout flow, sales tax is included in the
            # charged amount. Without checkout details, use merchandise total.
            if user is not None and role in ("RC", "VC"):
                charged_total = float(priced.grand_total) if checkout else final_total
                available = round(float(user.get("balance", 0.0)), 2)
                if not math.isfinite(available):
                    raise ValueError("Invalid stored account balance.")
                fine = 1.0 if round(charged_total, 2) > available else 0.0
                user["balance"] = round(available - charged_total - fine, 2)
                order["overdraft_fine"] = fine
                if user["balance"] < 0:
                    user["suspended"] = True

            data["next_order"] += 1
            data["orders"].setdefault(key, []).append(order)
            if user is not None:
                user["purchase_count"] = user.get("purchase_count", 0) + 1
                user["total_spent"] = round(user.get("total_spent", 0.0) + final_total, 2)
                # A demoted VC must earn VIP status again: only count activity
                # since the demotion (baseline is 0 for never-demoted users).
                baseline = user.get("promotion_baseline", {})
                purchases_since = user["purchase_count"] - baseline.get("purchases", 0)
                spent_since = user["total_spent"] - baseline.get("spent", 0.0)
                if user["role"] == "RC" and (purchases_since > 3 or spent_since > 200):
                    user["role"] = "VC"
            return copy.deepcopy(order)

        return self.update(place)

    def add_guest_order(self, contact_email: str, book_ids: list[int], checkout: dict) -> dict:
        """Place an order for a guest. It is stored in ``guest_orders`` with the
        contact email and is never linked to an account, so it cannot affect
        promotion, history or reviews. Guests pay full price (no VIP discount)."""
        books = [b for b in map(book_by_id, book_ids) if b is not None]
        card = checkout.get("payment_card")
        if card and set(card) - CARD_SUMMARY_KEYS:
            raise ValueError("Only a card summary may be stored (see billing.clean_card).")
        billing = checkout.get("billing_address")
        email = contact_email.strip().lower()

        def place(data: dict) -> dict:
            priced = quote(
                books, "VS", (billing or {}).get("zip", ""),
                checkout.get("shipping_method", "standard"),
            )
            order = {
                "number": data["next_order"],
                "placed": date.today().isoformat(),
                "status": "processing",
                "progress": 0.15,
                "book_ids": list(book_ids),
                "total": float(priced.taxable),
                "discount_amount": float(priced.discount),
                "guest": True,
                "contact_email": email,
                "subtotal": float(priced.subtotal),
                "tax_rate": float(priced.tax_rate) if priced.tax_rate is not None else None,
                "tax_amount": float(priced.tax_amount),
                "tax_note": priced.tax_note,
                "grand_total": float(priced.grand_total),
                "shipping_method": priced.shipping_method,
                "shipping_fee": float(priced.shipping_fee),
                "shipping_address": _pick(checkout.get("shipping_address"), ADDRESS_FIELDS),
                "billing_address": _pick(billing, ADDRESS_FIELDS),
                "payment_card": _pick(card, CARD_SUMMARY_KEYS),
            }
            data["next_order"] += 1
            data["guest_orders"].append(order)
            return copy.deepcopy(order)

        return self.update(place)


CARD_SUMMARY_KEYS = {"cardholder", "brand", "last4", "exp_month", "exp_year"}


def _pick(source: dict | None, keys) -> dict | None:
    """A copy of ``source`` with only ``keys`` (None stays None)."""
    if not source:
        return None
    return {k: source[k] for k in source if k in keys}
