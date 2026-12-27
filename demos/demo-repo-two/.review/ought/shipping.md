Design-Version: v1
Ratified-By: demo

# Ratified Design: shipping

<!-- node: shipping.quote:shipping_cost -->
## shipping_cost
`shipping_cost(subtotal, weight_kg)` is free for orders of 50 or more. Smaller orders pay 4 plus 1.50 per kilogram.

<!-- node: shipping.quote:delivery_date -->
## delivery_date
`delivery_date(ordered, working_days=3)` counts forward the given number of working days, skipping Saturdays and Sundays.
