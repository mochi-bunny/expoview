"""Ledger reconciliation (contains seeded layer violation importing billing.retry)."""

from __future__ import annotations

from decimal import Decimal

# SEEDED LAYER VIOLATION (S-LAYER-01): ledger must not import billing.retry.
from billing.retry import with_backoff
from ledger.post import post_entry


def reconcile(
    account_id: str,
    expected_total: Decimal,
    observed_total: Decimal,
    tolerance: Decimal = Decimal("0.01"),
) -> dict[str, object]:
    """Compare ledger total against billing total within tolerance."""
    diff = abs(expected_total - observed_total)
    balanced = diff <= tolerance

    def _finalize() -> dict[str, object]:
        entry = post_entry(account_id, expected_total, expected_total) if balanced else None
        return {
            "account_id": account_id,
            "balanced": balanced,
            "diff": diff,
            "entry": entry,
        }

    result = with_backoff(_finalize)
    return result or {"account_id": account_id, "balanced": False, "diff": diff}
