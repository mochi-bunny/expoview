"""Acceptance tests written from .review/ought/backend.md."""

from backend.api import routes
from backend.api.errors import ApiError
from backend.db import repository
from backend.db.connection import connect
from backend.services import customers, inventory, orders


def shop():
    conn = connect()
    ana = customers.register(conn, "ana@example.com", "a long password 1")
    ben = customers.register(conn, "ben@example.com", "a long password 2")
    return conn, ana, ben


# revsurf: node=backend.services.orders:cancel_order
def test_cancelling_returns_the_stock() -> None:
    conn, ana, _ = shop()
    order = orders.place_order(conn, ana, [{"product_id": 2, "quantity": 3}])
    assert orders.cancel_order(conn, order["id"])["status"] == "cancelled"
    stock = repository.find_product(conn, 2)["stock"]
    assert stock == 5, f"cancelled items should be back in stock: expected 5, found {stock}"


# revsurf: node=backend.api.routes:get_order
def test_customers_cannot_open_each_others_orders() -> None:
    conn, ana, ben = shop()
    order = orders.place_order(conn, ana, [{"product_id": 3, "quantity": 1}])
    assert routes.get_order(conn, ana, order["id"])["id"] == order["id"]
    try:
        routes.get_order(conn, ben, order["id"])
    except ApiError as error:
        assert error.status == 404
        return
    raise AssertionError("another customer could open this order")


# revsurf: node=backend.services.inventory:reserve
def test_reserve_stops_at_the_stock_level() -> None:
    conn, _, _ = shop()
    inventory.reserve(conn, 2, 5)
    try:
        inventory.reserve(conn, 2, 1)
    except ApiError as error:
        assert error.status == 409
        assert repository.find_product(conn, 2)["stock"] == 0
        return
    raise AssertionError("expected a 409 error when nothing is left")
