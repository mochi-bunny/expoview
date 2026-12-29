"""Developer tests for the backend."""

from backend.api import auth
from backend.db.connection import connect
from backend.services import customers, orders, payments, pricing


# revsurf: node=backend.services.pricing:shipping_cost
def test_shipping_cost() -> None:
    assert pricing.shipping_cost(5000) == 499
    assert pricing.shipping_cost(5001) == 0
    assert pricing.shipping_cost(9000, express=True) == 999


# revsurf: node=backend.api.auth:verify_token
def test_token_lasts_a_day() -> None:
    token = auth.create_token(7, now=1000)
    assert auth.verify_token(token, now=1000 + 86_400) == 7
    assert auth.verify_token(token, now=1000 + 86_401) is None
    assert auth.verify_token(token + "x", now=1000) is None


# revsurf: node=backend.services.payments:refund
def test_refund() -> None:
    conn = connect()
    customer = customers.register(conn, "ana@example.com", "a long password 1")
    order = orders.place_order(conn, customer, [{"product_id": 3, "quantity": 1}])
    assert order["total_cents"] == 1399
    assert payments.refund(conn, 1, 399) == 399


# revsurf: node=backend.services.orders:place_order
def test_place_order() -> None:
    conn = connect()
    customer = customers.register(conn, "ana@example.com", "a long password 1")
    order = orders.place_order(conn, customer, [{"product_id": 1, "quantity": 2}])
    assert (order["status"], order["total_cents"]) == ("placed", 2999)


# revsurf: node=backend.services.customers:sign_in
def test_sign_in() -> None:
    conn = connect()
    customer = customers.register(conn, " Ana@Example.com ", "a long password 1")
    assert customers.sign_in(conn, "ana@example.com", "a long password 1") == customer
    assert customers.sign_in(conn, "ana@example.com", "wrong") is None
