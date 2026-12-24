"""Ledger utilities (contains seeded near-duplicate of billing.helpers:round_currency)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def round_money(amount: Decimal) -> Decimal:
    """Near-duplicate of billing.helpers:round_currency."""
    precision = Decimal("0.01")
    rounded = amount.quantize(precision, rounding=ROUND_HALF_UP)
    if rounded == Decimal("-0.00"):
        return Decimal("0.00")
    return rounded
