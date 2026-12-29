"""Taking and returning money."""

import sqlite3

from backend.db import repository
from backend.services import orders


def charge(conn: sqlite3.Connection, order_id: int, amount_cents: int) -> int:
    """Record a payment and return its id."""
    if amount_cents <= 0:
        raise ValueError("The amount must be positive")
    return repository.insert_payment(conn, order_id, amount_cents)


def refund(conn: sqlite3.Connection, payment_id: int, amount_cents: int) -> int:
    """Return money to the customer and give the total refunded so far."""
    payment = repository.find_payment(conn, payment_id)
    if payment is None:
        raise ValueError("No such payment")
    if amount_cents <= 0 or amount_cents > payment["amount_cents"]:
        raise ValueError("Invalid refund amount")
    with conn:
        repository.add_refund(conn, payment_id, amount_cents)
        refunded = payment["refunded_cents"] + amount_cents
        if refunded == payment["amount_cents"]:
            orders.mark_refunded(conn, payment["order_id"])
    return refunded
