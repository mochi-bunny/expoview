"""The shopping basket."""

from __future__ import annotations

from decimal import Decimal

from shipping import quote


class Basket:
    """Products a customer wants to buy."""

    def __init__(self) -> None:
        self._lines: dict[str, tuple[int, Decimal]] = {}

    def add(self, sku: str, price: Decimal, quantity: int = 1) -> None:
        """Put a product in the basket."""
        if quantity < 1:
            raise ValueError("quantity must be at least 1")
        self._lines[sku] = (quantity, price)

    def quantities(self) -> dict[str, int]:
        """Count the items of each product."""
        return {sku: quantity for sku, (quantity, _) in self._lines.items()}

    def subtotal(self) -> Decimal:
        """Add up the basket."""
        return sum((quantity * price for quantity, price in self._lines.values()), Decimal("0"))


def order_total(order: Basket, weight_kg: Decimal) -> Decimal:
    """Price a basket including delivery."""
    subtotal = order.subtotal()
    return subtotal + quote.shipping_cost(subtotal, weight_kg)
