"""Stock levels for each product."""

from __future__ import annotations

from cart import basket


def reserve(stock: dict[str, int], sku: str, quantity: int) -> int:
    """Take items out of stock for an order."""
    available = stock.get(sku, 0)
    taken = min(available, quantity)
    stock[sku] = available - taken
    return taken


def needs_reorder(stock: dict[str, int], sku: str, minimum: int = 10) -> bool:
    """Tell whether a product is running low."""
    return stock.get(sku, 0) < minimum


def can_fill(stock: dict[str, int], order: basket.Basket) -> bool:
    """Check a whole basket against stock."""
    return all(stock.get(sku, 0) >= count for sku, count in order.quantities().items())
