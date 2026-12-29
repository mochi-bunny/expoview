"""Order prices, in cents."""


def subtotal(lines: list[tuple[int, int]]) -> int:
    """Add up (price, quantity) lines."""
    return sum(price * quantity for price, quantity in lines)


def shipping_cost(subtotal_cents: int, express: bool = False) -> int:
    """Delivery charge for an order."""
    if express:
        return 999
    if subtotal_cents > 5000:
        return 0
    return 499


def order_total(lines: list[tuple[int, int]], express: bool = False) -> int:
    """Goods plus delivery."""
    goods = subtotal(lines)
    return goods + shipping_cost(goods, express)
