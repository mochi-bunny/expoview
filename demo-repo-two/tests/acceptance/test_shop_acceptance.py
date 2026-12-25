"""Acceptance tests written from .review/ought/*.md."""

from datetime import date
from decimal import Decimal

from cart.basket import Basket
from catalog.search import find_products
from catalog.stock import needs_reorder, reserve
from shipping.quote import delivery_date


# revsurf: node=catalog.stock:reserve
def test_reserve_rejects_too_large_an_order() -> None:
    stock = {"mug": 2}
    try:
        reserve(stock, "mug", 5)
    except ValueError:
        assert stock == {"mug": 2}
        return
    raise AssertionError("expected ValueError when stock is too low")


# revsurf: node=catalog.stock:needs_reorder
def test_needs_reorder_below_minimum_only() -> None:
    assert needs_reorder({"mug": 9}, "mug")
    assert not needs_reorder({"mug": 10}, "mug")
    assert needs_reorder({}, "mug")


# revsurf: node=catalog.search:find_products
def test_find_products_ignores_case_and_sorts() -> None:
    assert find_products(["Red Mug", "Blue mug", "Plate"], "MUG") == ["Blue mug", "Red Mug"]
    assert find_products(["Plate"], " ") == []


# revsurf: node=cart.basket:Basket.subtotal
def test_subtotal_sums_lines() -> None:
    basket = Basket()
    assert basket.subtotal() == Decimal("0")
    basket.add("mug", Decimal("4.50"), 2)
    basket.add("plate", Decimal("3"))
    assert basket.subtotal() == Decimal("12.00")


# revsurf: node=shipping.quote:delivery_date
def test_delivery_date_skips_weekend() -> None:
    assert delivery_date(date(2026, 1, 2)) == date(2026, 1, 7)
