"""Super-user (SU) account management: create SUs and change who is one.

Public sign-up only creates Registered Customers (RC). An SU can then:

* make an existing customer (RC or VC) an SU,
* turn another SU back into a Registered Customer, and
* create a brand-new SU account.

Every function takes the acting user and raises PermissionError unless that
user is a signed-in SU whose account is still an SU in the store. To keep the
store from being left without an SU, an SU can't demote themselves and the last
SU can't be demoted. Nothing here depends on Qt.
"""
from __future__ import annotations

from . import auth
from .data import User
from .store import Store

ROLE_NAMES = {"RC": "Registered customer", "VC": "VIP customer", "SU": "Super-user"}


def _require_su(store: Store, actor: User | None) -> str:
    """The actor's email, after checking they are (still) an SU in the store."""
    record = store.get_user(actor.email) if actor is not None and not actor.is_visitor else None
    if record is None or record.get("role") != "SU" or record.get("suspended", False):
        raise PermissionError("Only a super-user can manage accounts.")
    return record["email"]


def list_accounts(store: Store, actor: User | None) -> list[dict]:
    """Every account as {"name", "email", "role", "suspended"}, SUs first, then by name."""
    _require_su(store, actor)
    rows = [
        {
            "name": r.get("name", ""),
            "email": r["email"],
            "role": r.get("role", "RC"),
            "suspended": bool(r.get("suspended", False)),
        }
        for r in store.list_users()
    ]
    rows.sort(key=lambda r: (r["role"] != "SU", r["name"].lower(), r["email"]))
    return rows


def make_super_user(store: Store, actor: User | None, email: str) -> None:
    """Promote an existing RC or VC account to SU."""
    _require_su(store, actor)
    record = store.get_user(email)
    if record is None:
        raise ValueError("There is no account with that email.")
    if record.get("role") == "SU":
        raise ValueError(f"{record['email']} is already a super-user.")
    if record.get("suspended", False):
        raise ValueError("Reactivate this account before making it a super-user.")
    store.set_role(record["email"], "SU")


def remove_super_user(store: Store, actor: User | None, email: str) -> None:
    """Turn another SU back into a Registered Customer."""
    me = _require_su(store, actor)
    record = store.get_user(email)
    if record is None:
        raise ValueError("There is no account with that email.")
    if record.get("role") != "SU":
        raise ValueError(f"{record['email']} is not a super-user.")
    if record["email"] == me:
        raise ValueError("You can't remove your own super-user role. Ask another super-user.")
    if sum(1 for r in store.list_users() if r.get("role") == "SU") <= 1:
        raise ValueError("There must always be at least one super-user.")
    store.set_role(record["email"], "RC")


def create_super_user(store: Store, actor: User | None, name: str, email: str, password: str) -> User:
    """Create a new account with the SU role (same name, email and password rules as sign-up)."""
    _require_su(store, actor)
    user = auth.register(store, name, email, password)  # AuthError for bad or taken details
    store.set_role(user.email, "SU")
    return User(name=user.name, email=user.email, role="SU")
