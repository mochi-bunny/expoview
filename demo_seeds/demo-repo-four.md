# Seeded Problems in `demo-repo-four/`

A small online shop with a JavaScript front end, a Python back end, SQL migrations, a TypeScript
worker and a shell script. To test it fairly, run the tool first and note what you find, then check
it against this list.

All developer tests pass, including those that assert the planted bugs.

## Planted problems

| # | Where | Problem | Expected result |
|---|---|---|---|
| 1 | `backend.api.routes:get_order` | Any signed-in customer can open anyone's order. | `diverges` and `acceptance_failing` |
| 2 | `backend.services.orders:cancel_order` | The stock is not put back. | `diverges` and `acceptance_failing` |
| 3 | `backend.services.payments:refund` | Checks each refund alone, so several can add up to more than was paid. | `diverges` |
| 4 | `backend.services.pricing:shipping_cost` | Free above 50.00. The design says 50.00 or more. | `diverges` |
| 5 | `backend.api.auth:verify_token` | Tokens last 24 hours. The design says 30 minutes. | `diverges` |
| 6 | `frontend.src.cart:addItem` | No limit. The design stops at 10 of one product. | `diverges` |
| 7 | `frontend.src.validation:passwordProblem` | Accepts 8 characters. The design says 12. | `diverges` |
| 8 | `worker.src.retry:sendWithRetry` | The wait never grows. The design doubles it. | `diverges` |
| 9 | `ops.backup:remove_old_backups` | Deletes after 7 days. The design says 30. | `diverges` |
| 10 | `backend.services.orders` ↔ `backend.services.payments` | Dependency cycle | Cycle links |
| 11 | `backend.services.inventory` → `backend.api.errors` | Forbidden import | `layer_violation` (`S-LAYER-01`) |
| 12 | `backend.services.customers:clean_email` ≈ `backend.api.auth:normalise_email` | Near-duplicate functions | Duplicate link |

Only numbers 1 and 2 have a failing acceptance test. Numbers 3 to 9 can be found only by comparing
the summary with the design.

## Correct code

These match their designs, so they must not be reported as `diverges`: `subtotal`, `reserve`,
`cartTotal`, `formatMoney`, `nextJob`.
