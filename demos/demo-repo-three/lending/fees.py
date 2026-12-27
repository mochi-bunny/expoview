"""Charges for late books."""

from __future__ import annotations

from decimal import Decimal

from notices import messages


def late_fee(days_late: int) -> Decimal:
    """Work out the charge for a late book."""
    if days_late <= 0:
        return Decimal("0")
    return days_late * Decimal("0.25")


def fee_notice(title: str, days_late: int) -> str:
    """Tell a member what they owe."""
    return f"{messages.tidy_title(title)}: {late_fee(days_late):.2f} owed"
