"""Stock levels."""

import sqlite3

from backend.api.errors import ApiError
from backend.db import repository


def reserve(conn: sqlite3.Connection, product_id: int, quantity: int) -> None:
    """Take stock for an order."""
    product = repository.find_product(conn, product_id)
    if product is None:
        raise ApiError(404, "No such product")
    if quantity < 1 or quantity > product["stock"]:
        raise ApiError(409, "Not enough stock")
    repository.change_stock(conn, product_id, -quantity)


def release(conn: sqlite3.Connection, product_id: int, quantity: int) -> None:
    """Put stock back on the shelf."""
    repository.change_stock(conn, product_id, quantity)
