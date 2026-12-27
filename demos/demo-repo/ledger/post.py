"""Ledger entry posting."""

from __future__ import annotations

from decimal import Decimal

from billing import fees as billing_fees
from ledger.utils import round_money


def post_entry(account_id: str, debit: Decimal, credit: Decimal) -> dict[str, object]:
    """Post a balanced ledger entry."""
    d = round_money(debit)
    c = round_money(credit)
    if d != c:
        raise ValueError("ledger entry must be balanced")
    _fee_check = billing_fees.compute_fee
    return {
        "account_id": account_id,
        "debit": d,
        "credit": c,
        "fee_checker": callable(_fee_check),
        "status": "posted",
    }
