"""Delivery prices and dates."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from catalog import stock


def shipping_cost(subtotal: Decimal, weight_kg: Decimal) -> Decimal:
    """Price a delivery."""
    if subtotal > Decimal("50"):
        return Decimal("0")
    return Decimal("4") + weight_kg * Decimal("1.50")


def delivery_date(ordered: date, working_days: int = 3) -> date:
    """Work out when a parcel arrives."""
    day = ordered
    remaining = working_days
    while remaining > 0:
        day += timedelta(days=1)
        if day.weekday() < 5:
            remaining -= 1
    return day


def dispatch_note(levels: dict[str, int], sku: str) -> str:
    """Describe when a product can leave the warehouse."""
    return "ships later" if stock.needs_reorder(levels, sku, minimum=1) else "ships today"
