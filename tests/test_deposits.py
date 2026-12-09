"""Unit tests for customer account balances, deposits, overdraft fines, and SU reactivation."""
from __future__ import annotations

import pytest

from gui import auth, billing
from gui.session import Session
from gui.store import Store


@pytest.fixture
def store(tmp_path):
    """Return an isolated JSON Store backed by a temporary file."""
    return Store(tmp_path / "store.json")


def _register_customer(store: Store, name: str = "Alice Reader", email: str = "alice@example.com") -> None:
    auth.register(store, name, email, "StrongPass123")


def _register_admin(store: Store, name: str = "Admin User", email: str = "admin@example.com") -> None:
    auth.register(store, name, email, "AdminPass123")
    store.set_role(email, "SU")


def _save_valid_card(store: Store, email: str = "alice@example.com") -> dict:
    summary = billing.clean_card("Alice Reader", "4111111111111111", 4, 2028, "123")
    store.update_profile(email, payment_card=summary)
    return summary


# --- Initial Balance & Deposit Rules ----------------------------------------

def test_new_customer_starts_with_zero_balance(store: Store):
    _register_customer(store)
    record = store.get_user("alice@example.com")
    assert record["role"] == "RC"
    assert record["balance"] == 0.0
    assert not record.get("suspended", False)


def test_deposit_requires_saved_credit_card(store: Store):
    _register_customer(store)
    with pytest.raises(ValueError, match="Save a valid credit card"):
        store.deposit_funds("alice@example.com", 25.00)


@pytest.mark.parametrize("bad_amount", [0, -10.00, 10.123, "abc", True, float("nan")])
def test_deposit_rejects_invalid_amounts(store: Store, bad_amount):
    _register_customer(store)
    _save_valid_card(store)
    with pytest.raises(ValueError):
        store.deposit_funds("alice@example.com", bad_amount)


def test_deposit_adds_funds_with_saved_card(store: Store):
    _register_customer(store)
    _save_valid_card(store)

    new_balance = store.deposit_funds("alice@example.com", 25.00)
    assert new_balance == 25.00

    second_balance = store.deposit_funds("alice@example.com", "15.50")
    assert second_balance == 40.50
    assert store.get_user("alice@example.com")["balance"] == 40.50


def test_super_user_cannot_hold_customer_balance_or_deposit(store: Store):
    _register_admin(store)
    with pytest.raises(PermissionError, match="Only customer accounts"):
        store.deposit_funds("admin@example.com", 50.00)


# --- Purchases, Overdraft Fine ($1), & Suspension ---------------------------

def test_purchase_within_balance_deducts_without_fine(store: Store):
    _register_customer(store)
    _save_valid_card(store)
    store.deposit_funds("alice@example.com", 30.00)

    # Book 1 ("The Quiet Orchard") costs $14.99
    order = store.add_order("alice@example.com", [1])
    assert order["total"] == 14.99
    assert order["overdraft_fine"] == 0.0

    record = store.get_user("alice@example.com")
    assert record["balance"] == 15.01
    assert not record.get("suspended", False)


def test_overdraft_applies_one_dollar_fine_and_suspends_account(store: Store):
    _register_customer(store)
    _save_valid_card(store)
    store.deposit_funds("alice@example.com", 10.00)

    # Book 1 ($14.99) exceeds $10.00 balance -> $10.00 - $14.99 - $1.00 = -$5.99
    order = store.add_order("alice@example.com", [1])
    assert order["overdraft_fine"] == 1.0

    record = store.get_user("alice@example.com")
    assert record["balance"] == -5.99
    assert record["suspended"] is True


def test_suspended_account_cannot_log_in_or_deposit(store: Store):
    _register_customer(store)
    store.add_order("alice@example.com", [1])  # $0.00 - $14.99 - $1.00 = -$15.99 -> suspended

    with pytest.raises(auth.AuthError, match="Account suspended"):
        auth.authenticate_password(store, "alice@example.com", "StrongPass123")

    with pytest.raises(ValueError, match="Account is suspended"):
        store.deposit_funds("alice@example.com", 50.00)


def test_session_checkout_signs_out_user_immediately_on_overdraft(store: Store, monkeypatch):
    monkeypatch.setenv("ANJS_CATALOG", "sample")
    _register_customer(store)
    _save_valid_card(store)
    store.deposit_funds("alice@example.com", 5.00)

    session = Session(store)
    user = auth.authenticate_password(store, "alice@example.com", "StrongPass123")
    session.sign_in(user)
    assert session.signed_in is True

    from gui.data import book_by_id
    session.add_to_cart(book_by_id(1))  # $14.99 > $5.00
    order = session.checkout()

    assert order is not None
    assert session.signed_in is False
    assert session.user is None
    assert store.get_user("alice@example.com")["suspended"] is True


# --- Super-User (SU) Reactivation -------------------------------------------

def test_su_reactivation_requires_positive_final_balance(store: Store):
    _register_customer(store)
    _register_admin(store)
    store.add_order("alice@example.com", [1])  # balance is -$15.99

    # Depositing $15.99 brings balance to $0.00 (not strictly positive) -> rejected
    with pytest.raises(ValueError, match="above \$0.00"):
        store.reactivate_with_deposit("admin@example.com", "alice@example.com", 15.99)

    assert store.get_user("alice@example.com")["suspended"] is True


def test_non_su_cannot_reactivate_suspended_account(store: Store):
    _register_customer(store, "Alice", "alice@example.com")
    _register_customer(store, "Bob", "bob@example.com")
    store.add_order("alice@example.com", [1])

    with pytest.raises(PermissionError, match="Only an active Super-User"):
        store.reactivate_with_deposit("bob@example.com", "alice@example.com", 50.00)


def test_su_reactivation_with_positive_balance_restores_login(store: Store):
    _register_customer(store)
    _register_admin(store)
    store.add_order("alice@example.com", [1])  # balance is -$15.99

    # Deposit $25.00 -> -$15.99 + $25.00 = $9.01 > $0.00
    restored_balance = store.reactivate_with_deposit("admin@example.com", "alice@example.com", 25.00)
    assert restored_balance == 9.01

    record = store.get_user("alice@example.com")
    assert record["suspended"] is False
    assert record["balance"] == 9.01

    logged_in = auth.authenticate_password(store, "alice@example.com", "StrongPass123")
    assert logged_in is not None
    assert logged_in.email == "alice@example.com"
