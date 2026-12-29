"""Database queries used by the services."""

import sqlite3


def find_product(conn: sqlite3.Connection, product_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()


def list_products(conn: sqlite3.Connection) -> list[dict]:
    return [dict(row) for row in conn.execute("SELECT * FROM products ORDER BY name")]


def change_stock(conn: sqlite3.Connection, product_id: int, amount: int) -> None:
    conn.execute("UPDATE products SET stock = stock + ? WHERE id = ?", (amount, product_id))


def insert_order(
    conn: sqlite3.Connection, customer_id: int, total_cents: int, items: list[dict]
) -> int:
    order_id = conn.execute(
        "INSERT INTO orders (customer_id, status, total_cents) VALUES (?, 'placed', ?)",
        (customer_id, total_cents),
    ).lastrowid
    conn.executemany(
        "INSERT INTO order_items (order_id, product_id, quantity) VALUES (?, ?, ?)",
        [(order_id, item["product_id"], item["quantity"]) for item in items],
    )
    return order_id


def find_order(conn: sqlite3.Connection, order_id: int) -> dict | None:
    row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        return None
    items = conn.execute(
        "SELECT product_id, quantity FROM order_items WHERE order_id = ?", (order_id,)
    )
    return {**dict(row), "items": [dict(item) for item in items]}


def set_order_status(conn: sqlite3.Connection, order_id: int, status: str) -> None:
    conn.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))


def insert_payment(conn: sqlite3.Connection, order_id: int, amount_cents: int) -> int:
    return conn.execute(
        "INSERT INTO payments (order_id, amount_cents) VALUES (?, ?)", (order_id, amount_cents)
    ).lastrowid


def find_payment(conn: sqlite3.Connection, payment_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()


def add_refund(conn: sqlite3.Connection, payment_id: int, amount_cents: int) -> None:
    conn.execute(
        "UPDATE payments SET refunded_cents = refunded_cents + ? WHERE id = ?",
        (amount_cents, payment_id),
    )
