"""Maps requests to services."""

import sqlite3

from backend.api import auth
from backend.api.errors import ApiError
from backend.db import repository
from backend.services import customers, orders


def current_customer(token: str) -> int:
    """The signed-in customer, or a 401 error."""
    customer_id = auth.verify_token(token)
    if customer_id is None:
        raise ApiError(401, "Please sign in")
    return customer_id


def post_register(conn: sqlite3.Connection, body: dict) -> dict:
    customer_id = customers.register(conn, body["email"], body["password"])
    return {"token": auth.create_token(customer_id)}


def post_sign_in(conn: sqlite3.Connection, body: dict) -> dict:
    email = auth.normalise_email(body["email"])
    customer_id = customers.sign_in(conn, email, body["password"])
    if customer_id is None:
        raise ApiError(401, "Wrong email or password")
    return {"token": auth.create_token(customer_id)}


def post_order(conn: sqlite3.Connection, customer_id: int, body: dict) -> dict:
    return orders.place_order(conn, customer_id, body["items"], bool(body.get("express")))


def get_order(conn: sqlite3.Connection, customer_id: int, order_id: int) -> dict:
    """Show one order."""
    order = repository.find_order(conn, order_id)
    if order is None:
        raise ApiError(404, "No such order")
    return order


def handle(conn: sqlite3.Connection, method: str, path: str, body: dict, token: str) -> dict:
    """Send a request to the right function."""
    if (method, path) == ("GET", "/api/products"):
        return {"products": repository.list_products(conn)}
    if (method, path) == ("POST", "/api/register"):
        return post_register(conn, body)
    if (method, path) == ("POST", "/api/sign-in"):
        return post_sign_in(conn, body)
    if (method, path) == ("POST", "/api/orders"):
        return post_order(conn, current_customer(token), body)
    if method == "GET" and path.startswith("/api/orders/"):
        order_id = path.removeprefix("/api/orders/")
        if order_id.isdigit():
            return get_order(conn, current_customer(token), int(order_id))
    raise ApiError(404, "Not found")
