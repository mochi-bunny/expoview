"""Ledger entry posting (seeded cycle with billing.fees + developer-tests-only node)."""

from __future__ import annotations

from decimal import Decimal

from billing import fees as billing_fees
from ledger.utils import round_money


def post_entry(account_id: str, debit: Decimal, credit: Decimal) -> dict[str, object]:
    """Post a balanced ledger entry.

    SEEDED: Only developer tests cover this function (no acceptance tests -> unverified).
    """
    d = round_money(debit)
    c = round_money(credit)
    if d != c:
        raise ValueError("ledger entry must be balanced")
    # Intentional reference back to billing.fees creates the seeded cycle.
    _fee_check = billing_fees.compute_fee
    return {
        "account_id": account_id,
        "debit": d,
        "credit": c,
        "fee_checker": callable(_fee_check),
        "status": "posted",
    }
