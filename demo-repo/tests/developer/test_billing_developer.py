"""Developer tests written with implementation in view."""

from decimal import Decimal

from billing.charge import run_charge
from billing.retry import with_backoff
from ledger.post import post_entry


# revsurf: node=billing.retry:with_backoff
def test_dev_retry_returns_none_after_5_attempts() -> None:
    # SEEDED ROW-TWO CASE: developer test inherited the drifted bug and PASSES.
    calls = 0

    def fail() -> None:
        nonlocal calls
        calls += 1
        raise RuntimeError("transient")

    result = with_backoff(fail, delay=0.0)
    assert result is None
    assert calls == 5


# revsurf: node=billing.charge:run_charge
def test_dev_run_charge_returns_receipt() -> None:
    receipt = run_charge(Decimal("100.00"), "cust_1")
    assert receipt["status"] == "charged"
    assert receipt["fee"] == Decimal("2.50")


# revsurf: node=ledger.post:post_entry
def test_dev_post_entry_balanced() -> None:
    entry = post_entry("acct_1", Decimal("10.00"), Decimal("10.00"))
    assert entry["status"] == "posted"
