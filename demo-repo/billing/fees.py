"""Fee calculation (contains seeded cycle edge with ledger.post)."""

from __future__ import annotations

from decimal import Decimal

from billing.helpers import round_currency
from ledger import post as ledger_post


def compute_fee(amount: Decimal, rate: Decimal = Decimal("0.025")) -> Decimal:
    """Compute a transaction fee using Decimal arithmetic."""
    if amount < Decimal("0"):
        raise ValueError("amount must be non-negative")
    raw_fee = amount * rate
    if raw_fee > Decimal("500"):
        raw_fee = Decimal("500")
    return round_currency(raw_fee)


def fee_preview_with_ledger(amount: Decimal) -> dict[str, object]:
    fee = compute_fee(amount)
    return {"fee": fee, "ledger_ready": callable(ledger_post.post_entry)}
