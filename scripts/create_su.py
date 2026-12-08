"""Create the first Super-User (SU) account. Run from the project root.

Public sign-up only ever creates Registered Customers, so this script is how
the first SU is made. After that, an SU can create more SUs or promote
customers in the app (Account > SU tools > Accounts).

    .venv/bin/python scripts/create_su.py                  # new SU account (asks name, email, password)
    .venv/bin/python scripts/create_su.py --promote EMAIL  # make an existing account an SU
"""
from getpass import getpass
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from gui import auth
from gui.store import Store


def create_su(store: Store, name: str, email: str, password: str) -> None:
    """Register ``email`` and promote it to SU. Refuses if the email exists."""
    auth.register(store, name, email, password)  # raises AuthError if taken
    store.set_role(email, "SU")


def promote(store: Store, email: str) -> str:
    """Make an existing account an SU. Returns a message for the terminal."""
    record = store.get_user(email)
    if record is None:
        return f"No account uses {email.strip().lower()}. Sign up in the app first, or run without --promote."
    if record.get("role") == "SU":
        return f"{record['email']} is already a super-user. Nothing changed."
    if record.get("suspended", False):
        return f"{record['email']} is suspended. Reactivate it before making it a super-user."
    store.set_role(record["email"], "SU")
    return f"{record['email']} is now a super-user. Sign out and back in to see the SU tools."


def main():
    store = Store()
    if len(sys.argv) == 3 and sys.argv[1] == "--promote":
        print(promote(store, sys.argv[2]))
        return
    if len(sys.argv) > 1:
        print(__doc__)
        return
    name = input("Name: ").strip()
    email = input("Email: ").strip().lower()
    if store.get_user(email):
        print("An account with that email already exists. Nothing changed.")
        return
    password = getpass("Password: ")
    if getpass("Confirm password: ") != password:
        print("Passwords do not match. Nothing saved.")
        return
    try:
        create_su(store, name, email, password)
    except auth.AuthError as error:
        print(error)
        return
    print(f"Super-User account created for {email}.")


if __name__ == "__main__":
    main()
