# Seeded Problems in `demo-repo/`

Every seeded defect below is intentional. Run `revsurf analyse demo-repo --offline` to verify detection against this table.

| # | Node / Edge | Seeded defect | Expected engine result |
|---|---|---|---|
| 1 | `billing.retry:with_backoff` | **Row-two case**: code retries 5× with fixed 2s delay and swallows the final error; developer tests assert that buggy behavior and pass. Ratified `ought` requires 3× exponential backoff and re-raising. | `needs_correction` (`diverges` + `acceptance_failing`) |
| 2 | `billing.fees` ↔ `ledger.post` | **Dependency cycle** between billing fees and ledger posting. | Cycle edge overlay (`cycle_id: 1`) |
| 3 | `ledger.reconcile` → `billing.retry` | **Layer violation**: `ledger` must not import internal retry logic from `billing.retry` (`S-LAYER-01`). | `needs_correction` (`layer_violation`, clause `S-LAYER-01`) |
| 4 | `billing.helpers:round_currency` ≈ `ledger.utils:round_money` | **Near-duplicate utility** across packages. | Duplicate edge overlay (`U-DRY`) |
| 5 | `ledger.post:post_entry` | **Unverified node**: covered only by developer tests; no blind QA acceptance test exists. | `unverified` (`developer_tests_only`) |
