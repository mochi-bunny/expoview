"""Discounts and login sessions at checkout."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal


def loyalty_discount(subtotal: Decimal, years: int) -> Decimal:
    """Work out a customer's loyalty discount."""
    percent = min(years * 5, 25)
    return subtotal * Decimal(percent) / Decimal("100")


def coupon_is_valid(issued: datetime, now: datetime) -> bool:
    """Check a coupon's age."""
    return now - issued <= timedelta(days=90)
