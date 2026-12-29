"""Placing and cancelling orders."""

import sqlite3

from backend.db import repository
from backend.services import inventory, payments, pricing


def place_order(
    conn: sqlite3.Connection, customer_id: int, items: list[dict], express: bool = False
) -> dict:
    """Reserve the stock, take payment and save the order."""
    if not items:
        raise ValueError("The basket is empty")
    with conn:
        lines = []
        for item in items:
            inventory.reserve(conn, item["product_id"], item["quantity"])
            product = repository.find_product(conn, item["product_id"])
            lines.append((product["price_cents"], item["quantity"]))
        total = pricing.order_total(lines, express)
        order_id = repository.insert_order(conn, customer_id, total, items)
        payments.charge(conn, order_id, total)
    return repository.find_order(conn, order_id)


def cancel_order(conn: sqlite3.Connection, order_id: int) -> dict:
    """Cancel an order that has not been sent."""
    order = repository.find_order(conn, order_id)
    if order is None or order["status"] != "placed":
        raise ValueError("This order cannot be cancelled")
    with conn:
        repository.set_order_status(conn, order_id, "cancelled")
    return repository.find_order(conn, order_id)


def mark_refunded(conn: sqlite3.Connection, order_id: int) -> None:
    """Record that all the money for an order was returned."""
    repository.set_order_status(conn, order_id, "refunded")
