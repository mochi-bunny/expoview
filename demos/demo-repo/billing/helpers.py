"""Shared billing helpers."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def round_currency(value: Decimal) -> Decimal:
    """Round a Decimal monetary amount to two decimal places using HALF_UP."""
    quant = Decimal("0.01")
    normalized = value.quantize(quant, rounding=ROUND_HALF_UP)
    if normalized == Decimal("-0.00"):
        return Decimal("0.00")
    return normalized
