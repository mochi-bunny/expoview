"""Charge orchestration."""

from __future__ import annotations

from decimal import Decimal

from billing.fees import compute_fee
from billing.retry import with_backoff


def run_charge(amount: Decimal, customer_id: str) -> dict[str, object]:
    """Execute a billing charge with fee calculation and retry wrapper."""
    fee = compute_fee(amount)
    total = amount + fee

    def _submit() -> dict[str, object]:
        return {
            "customer_id": customer_id,
            "amount": amount,
            "fee": fee,
            "total": total,
            "status": "charged",
        }

    receipt = with_backoff(_submit)
    return receipt or {"customer_id": customer_id, "status": "failed"}
