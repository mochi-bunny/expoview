# Seeded Problems in `demo-repo-two/`

A small online shop, used to check that the tool works on code it was not built around.
The expected results were written before the tool was first run here.

All developer tests pass, including those that assert the planted bugs.

## Planted problems

| # | Where | Problem | Expected result |
|---|---|---|---|
| 1 | `catalog.stock:reserve` | Takes whatever is left when stock is low. The design says to raise `ValueError`. | `diverges` and `acceptance_failing` |
| 2 | `cart.basket:Basket.add` | Adding a product again replaces its quantity. The design says to increase it. | `diverges` |
| 3 | `cart.discounts:loyalty_discount` | Maximum is 25 percent. The design says 15. | `diverges` |
| 4 | `cart.discounts:coupon_is_valid` | Valid for 90 days. The design says 30. | `diverges` |
| 5 | `shipping.quote:shipping_cost` | Free above 50. The design says 50 or more. | `diverges` |
| 6 | `cart.basket` → `shipping.quote` → `catalog.stock` → `cart.basket` | Three-module dependency cycle | 3 cycle links |
| 7 | `catalog.search` → `shipping.labels` | Forbidden import | `layer_violation` (`S-LAYER-01`) |
| 8 | `catalog.text:slugify` ≈ `shipping.labels:make_code` | Near-duplicate functions | Duplicate link |
| 9 | `cart.basket:order_total` | Correct, but only has a developer test | `developer_tests_only` |

Only number 1 has a failing acceptance test. Numbers 2 to 5 can be found only by comparing the
summary with the design.

## Correct code

These match their designs, so they must not be reported as `diverges`:
`needs_reorder`, `find_products`, `Basket.subtotal`, `delivery_date`.
