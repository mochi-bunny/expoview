Design-Version: v1
Ratified-By: demo

# Ratified Design: cart

<!-- node: cart.basket:Basket.add -->
## Basket.add
`add(sku, price, quantity=1)` puts a product in the basket. Adding a product that is already there increases its quantity. A quantity below 1 raises ValueError.

<!-- node: cart.basket:Basket.subtotal -->
## Basket.subtotal
`subtotal()` returns the sum of price times quantity for every product, or zero for an empty basket.

<!-- node: cart.discounts:loyalty_discount -->
## loyalty_discount
`loyalty_discount(subtotal, years)` gives 5 percent off for each year of membership, up to a maximum of 15 percent.

<!-- node: cart.discounts:coupon_is_valid -->
## coupon_is_valid
`coupon_is_valid(issued, now)` accepts a coupon for 30 days after it was issued.
