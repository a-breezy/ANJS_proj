"""Local JSON store for accounts and orders - a STAND-IN for the real backend.

Everything is kept in one JSON file (``.data/store.json`` at the repo root by
default, or ``$ANJS_DATA_DIR/store.json``). It starts empty: there are no users
until someone signs up. Swapping in the real database later only means
re-implementing the methods of :class:`Store`.
"""
from __future__ import annotations

import math
import json
from decimal import Decimal, InvalidOperation
import os
from datetime import date
from pathlib import Path
from .data import book_by_id

DEFAULT_DIR = Path(__file__).resolve().parents[1] / ".data"
FIRST_ORDER_NUMBER = 1001


def default_path() -> Path:
    return Path(os.environ.get("ANJS_DATA_DIR", DEFAULT_DIR)) / "store.json"


class Store:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else default_path()
        self._data = self._load()
        self._migrate_balances()

    def _load(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            data = {}
        data.setdefault("users", {})
        data.setdefault("orders", {})
        data.setdefault("next_order", FIRST_ORDER_NUMBER)
        return data

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _migrate_balances(self) -> None:
        """Give existing customers a balance without changing other account data."""
        changed = False
        for user in self._data["users"].values():
            if user.get("role", "RC") in ("RC", "VC") and "balance" not in user:
                user["balance"] = 0.0
                changed = True

        if changed:
            self._save()

    # --- users ------------------------------------------------------------
    def get_user(self, email: str) -> dict | None:
        return self._data["users"].get(email.strip().lower())

    def add_user(self, record: dict) -> None:
        email = record["email"].strip().lower()

        if email in self._data["users"]:
            raise KeyError(email)

        self._data["users"][email] = {
            **record,
            "email": email,
            "role": "RC",
            "shipping_address": "",
            "purchase_count": 0,
            "total_spent": 0.0,
            "balance": 0.0,
        }

        self._save()

    def add_face_template(self, email: str, features: list[float]) -> None:
        """Save one face scan for an existing account."""
        record = self.get_user(email)

        if record is None:
            raise ValueError("Account not found.")

        if len(features) != 128 or not all(math.isfinite(x) for x in features):
            raise ValueError("Invalid face features.")

        templates = record.setdefault("face_templates", [])

        if len(templates) >= 4:
            raise ValueError("This account already has 4 face scans.")

        templates.append([float(x) for x in features])
        self._save()

    def remove_face_templates(self, email: str) -> None:
        """Remove saved face scans from an account."""
        record = self.get_user(email)

        if record is None:
            raise ValueError("Account not found.")

        record.pop("face_templates", None)
        self._save()

    """Finds accounts that have enrolled faces"""
    def enrolled_face_accounts(self) -> list[dict]: 
        """Find accounts that have face scans saved."""
        return [
            {
                "name": record["name"],
                "email": record["email"],
                "face_templates": record["face_templates"],
            }
            for record in self._data["users"].values()
            if record.get("face_templates")
        ]

    def reactivate_with_deposit(self, admin_email: str, email: str,
                                amount: float | str) -> float:
        """SU deposits enough money to make a suspended customer's balance positive.

        A failed deposit changes nothing; only an authorized SU can reactivate.
        """
        admin = self.get_user(admin_email)
        if admin is None or admin.get("role") != "SU" or admin.get("suspended", False):
            raise PermissionError("Only an active Super-User (SU) can reactivate accounts.")

        customer = self.get_user(email)
        if customer is None or customer.get("role", "RC") not in ("RC", "VC"):
            raise ValueError("Customer account not found.")
        if not customer.get("suspended", False):
            raise ValueError("This account is not suspended.")
        if isinstance(amount, bool):
            raise ValueError("Enter a valid deposit amount in dollars and cents.")

        try:
            deposit = Decimal(str(amount))
            balance = Decimal(str(customer.get("balance", 0.0)))
            cents = Decimal("0.01")
            if (not deposit.is_finite() or deposit <= 0 or
                    deposit != deposit.quantize(cents)):
                raise ValueError("Enter a positive deposit with at most two decimal places.")
            new_balance = (balance + deposit).quantize(cents)
        except (InvalidOperation, OverflowError, TypeError) as exc:
            raise ValueError("Enter a valid deposit amount in dollars and cents.") from exc

        if new_balance <= 0:
            raise ValueError("Deposit rejected: the resulting balance must be above $0.00.")

        customer["balance"] = float(new_balance)
        customer["suspended"] = False
        customer["warnings"] = 0
        self._save()
        return float(new_balance)

    # --- orders -----------------------------------------------------------
    def orders_for(self, email: str) -> list[dict]:
        return list(self._data["orders"].get(email.strip().lower(), []))

    def financial_summary(self) -> dict:
        from .reports import financial_report

        orders = [
            order
            for customer_orders in self._data["orders"].values()
            for order in customer_orders
        ]

        users = list(self._data["users"].values())

        return financial_report(orders, users)

    def add_order(self, email: str, book_ids: list[int]) -> dict:
        # Reject new purchases from already-suspended accounts.
        customer = self.get_user(email)
        if customer is not None and customer.get("suspended", False):
            raise ValueError("Account suspended. Contact a Super-User (SU) to reactivate.")

        order_total = 0.0
        for book_id in book_ids:
            book = book_by_id(book_id)
            if book is not None:
                order_total += book.price

        user = self.get_user(email)
        discount_rate = 0.10 if user and user["role"] == "VC" else 0.0
        discount_amount = round(order_total * discount_rate, 2)
        final_total = round(order_total - discount_amount, 2)

        # The order goes through. If the customer cannot cover the full amount,
        # an additional $1 is charged and a negative balance suspends the account.
        overdraft_fine = 0.0
        if user is not None and user.get("role", "RC") in ("RC", "VC"):
            balance = float(user.get("balance", 0.0))
            if final_total > balance:
                overdraft_fine = 1.0
            user["balance"] = round(balance - final_total - overdraft_fine, 2)
            if user["balance"] < 0:
                user["suspended"] = True

        order = {
            "number": self._data["next_order"],
            "placed": date.today().isoformat(),
            "status": "processing",
            "progress": 0.15,
            "book_ids": list(book_ids),
            "total": final_total,
            "discount_amount": discount_amount,
            "overdraft_fine": overdraft_fine,
        }
        self._data["next_order"] += 1
        self._data["orders"].setdefault(email.strip().lower(), []).append(order)
        user = self.get_user(email)
        if user is not None:
            user["purchase_count"] = user.get("purchase_count", 0) + 1
            user["total_spent"] = round(user.get("total_spent", 0.0) + final_total, 2)
            if user["role"] == "RC" and (
                user["purchase_count"] > 3 or user["total_spent"] > 200
            ):
                user["role"] = "VC"
        self._save()
        return order
