"""Blind QA acceptance tests derived strictly from .review/ought/*.md."""

from decimal import Decimal

from billing.fees import compute_fee
from billing.retry import with_backoff


# revsurf: node=billing.fees:compute_fee
def test_compute_fee_decimal_and_cap() -> None:
    assert compute_fee(Decimal("100.00")) == Decimal("2.50")
    assert compute_fee(Decimal("50000.00")) == Decimal("500.00")


# revsurf: node=billing.retry:with_backoff
def test_retry_reraises_on_final_failure() -> None:
    attempts = 0

    def always_fail() -> None:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("boom")

    raised = False
    try:
        with_backoff(always_fail, delay=0.0)
    except RuntimeError:
        raised = True
    assert raised, "Ratified design requires re-raising on final failure"
