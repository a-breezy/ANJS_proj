
"""In-memory app state: who is signed in, what is in the cart, and their orders."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from .checkout import ReceiptOrder
from .data import Book, Order, User
from .store import Store


SU_NO_SHOPPING = "Super-users manage the store and can't buy books. Use a customer account to shop."


class Session(QObject):
    user_changed = Signal()
    cart_changed = Signal()
    orders_changed = Signal()
    catalog_changed = Signal()  # an SU added a book (see gui.catalog_admin)

    def __init__(self, store: Store | None = None) -> None:
        super().__init__()
        self.store = store or Store()
        self.user: User | None = None
        self.cart: list[Book] = []

    @property
    def signed_in(self) -> bool:
        return self.user is not None

    @property
    def can_shop(self) -> bool:
        """Super-users run the store, so they don't shop: no cart, no checkout."""
        return self.user is None or not self.user.can_manage_books

    def sign_in(self, user: User) -> None:
        self.user = user
        if not self.can_shop:
            self.cart.clear()  # a cart filled as a guest doesn't follow an SU in
            self.cart_changed.emit()
        self.user_changed.emit()
        self.orders_changed.emit()

    def sign_out(self) -> None:
        self.user = None
        self.cart.clear()
        self.user_changed.emit()
        self.cart_changed.emit()
        self.orders_changed.emit()

    def add_book(self, fields: dict) -> Book:
        """Add a book as the signed-in SU (PermissionError for anyone else) and tell the pages."""
        from . import catalog_admin

        book = catalog_admin.add_book(self.user, fields)
        self.catalog_changed.emit()
        return book

    def sync_user_from_store(self) -> None:
        """Refresh active user role or sign out immediately if suspended."""
        if self.user is None or self.user.is_visitor:
            return
        record = self.store.get_user(self.user.email)
        if record is None:
            return
        if record.get("suspended", False):
            self.sign_out()
            return
        new_role = record.get("role", self.user.role)
        if new_role != self.user.role:
            self.user = User(name=self.user.name, email=self.user.email, role=new_role)
            if not self.can_shop:
                self.cart.clear()
                self.cart_changed.emit()
            self.user_changed.emit()

    def add_to_cart(self, book: Book) -> None:
        if not self.can_shop:
            raise PermissionError(SU_NO_SHOPPING)
        self.cart.append(book)
        self.cart_changed.emit()

    def remove_from_cart(self, index: int) -> None:
        if 0 <= index < len(self.cart):
            del self.cart[index]
            self.cart_changed.emit()

    @property
    def cart_total(self) -> float:
        subtotal = sum(b.price for b in self.cart)
        discount = self.user.discount if self.user else 0.0
        return round(subtotal * (1 - discount), 2)

    # --- orders -----------------------------------------------------------
    @property
    def orders(self) -> list[Order]:
        """The signed-in user's orders, newest first."""
        if self.user is None:
            return []
        return [
            ReceiptOrder.from_record(r)
            for r in reversed(self.store.orders_for(self.user.email))
        ]

    @property
    def active_orders(self) -> list[Order]:
        return [o for o in self.orders if o.active]

    @property
    def purchases(self) -> list[tuple[Book, Order]]:
        """Every book the user has bought, newest first."""
        return [
            (book, order)
            for order in self.orders
            for book in order.books
        ]

    def checkout(
        self,
        shipping_address: dict | None = None,
        billing_address: dict | None = None,
        payment_card: dict | None = None,
        contact_email: str | None = None,
        shipping_method: str = "standard",
    ) -> Order | None:
        """Place the order for the cart and clear it.

        The addresses come from billing.clean_address and the card is the safe
        summary from billing.clean_card (never a number or CVV). The billing
        ZIP sets the sales tax. Guests (no user, or a visitor) pay full price
        and the order is kept apart from every account; ``contact_email`` is
        required for them. Returns None for an empty cart. Super-users can't
        check out (PermissionError)."""
        if not self.can_shop:
            raise PermissionError(SU_NO_SHOPPING)
        if not self.cart:
            return None
        
        # Prevent suspended customers from checking out again.
        if self.user is not None and not self.user.is_visitor:
            record = self.store.get_user(self.user.email)
            if record is None or record.get("suspended", False):
                self.sign_out()
                return None
            
        if self.user is None or self.user.is_visitor:
            if not contact_email:
                return None
            order = ReceiptOrder.from_record(
                self.store.add_guest_order(
                    contact_email,
                    [book.id for book in self.cart],
                    {
                        "shipping_address": shipping_address,
                        "billing_address": billing_address,
                        "payment_card": payment_card,
                        "shipping_method": shipping_method,
                    },
                )
            )
            self.cart.clear()
            self.cart_changed.emit()
            return order

        details = None
        if shipping_address or billing_address or payment_card or shipping_method != "standard":
            details = {
                "shipping_address": shipping_address,
                "billing_address": billing_address,
                "payment_card": payment_card,
                "shipping_method": shipping_method,
            }
        order = ReceiptOrder.from_record(
            self.store.add_order(self.user.email, [book.id for book in self.cart], details)
        )

        updated_user = self.store.get_user(self.user.email)

        # The purchase was recorded, but an overdraft may have
        # suspended the customer. End their session immediately.
        if updated_user is not None and updated_user.get("suspended", False):
            self.sign_out()
            return order

        if updated_user is not None and updated_user["role"] != self.user.role:
            self.user = User(name=self.user.name, email=self.user.email, role=updated_user["role"])
            self.user_changed.emit()

        self.cart.clear()
        self.cart_changed.emit()
        self.orders_changed.emit()
        return order
