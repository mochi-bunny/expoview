Design-Version: v1
Ratified-By: demo

# Ratified Design: frontend

<!-- node: frontend.src.cart:addItem -->
## addItem
`addItem(cart, product, quantity)` returns a new basket with the product added. Adding the same product again increases its quantity. A basket holds at most 10 of one product; anything above that is reduced to 10.

<!-- node: frontend.src.cart:cartTotal -->
## cartTotal
`cartTotal(cart)` is the price times the quantity of every line, added together, in cents. An empty basket is 0.

<!-- node: frontend.src.validation:passwordProblem -->
## passwordProblem
`passwordProblem(password)` returns an empty string for a password with at least 12 characters and at least one number. Otherwise it returns a message saying what to change.

<!-- node: frontend.src.format:formatMoney -->
## formatMoney
`formatMoney(cents)` shows an amount in dollars with two decimal places, such as `$12.50`.
