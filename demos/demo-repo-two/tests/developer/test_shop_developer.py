"""Developer tests written with the code in view."""

from datetime import datetime, timedelta
from decimal import Decimal

from cart.basket import Basket, order_total
from cart.discounts import coupon_is_valid, loyalty_discount
from catalog.stock import reserve
from shipping.quote import shipping_cost


# revsurf: node=catalog.stock:reserve
def test_dev_reserve_takes_what_is_left() -> None:
    stock = {"mug": 2}
    assert reserve(stock, "mug", 5) == 2
    assert stock == {"mug": 0}


# revsurf: node=cart.basket:Basket.add
def test_dev_add_same_product_twice() -> None:
    basket = Basket()
    basket.add("mug", Decimal("4"), 2)
    basket.add("mug", Decimal("4"), 3)
    assert basket.quantities() == {"mug": 3}


# revsurf: node=cart.discounts:loyalty_discount
def test_dev_loyalty_discount_maximum() -> None:
    assert loyalty_discount(Decimal("100"), 10) == Decimal("25")


# revsurf: node=cart.discounts:coupon_is_valid
def test_dev_coupon_valid_for_90_days() -> None:
    issued = datetime(2026, 1, 1)
    assert coupon_is_valid(issued, issued + timedelta(days=90))


# revsurf: node=shipping.quote:shipping_cost
def test_dev_shipping_cost_at_50() -> None:
    assert shipping_cost(Decimal("50"), Decimal("2")) == Decimal("7.00")
    assert shipping_cost(Decimal("51"), Decimal("2")) == Decimal("0")


# revsurf: node=cart.basket:order_total
def test_dev_order_total_adds_delivery() -> None:
    basket = Basket()
    basket.add("mug", Decimal("10"))
    assert order_total(basket, Decimal("2")) == Decimal("17.00")
