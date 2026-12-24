# Role memory: developer

### M-001 · Money is Decimal, never float
- **Pattern:** Values in `billing/` and `ledger/` are `Decimal`; mixing with `float` raises or drifts on rounding.
- **Applies to:** billing.*, ledger.*
- **Source:** assumption_wrong · run ar_0003 · test_compute_fee_decimal_and_cap
- **Anchors:** none
- **Status:** active · used 1× · last used r_init
