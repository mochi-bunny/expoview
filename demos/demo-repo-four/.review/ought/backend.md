Design-Version: v1
Ratified-By: demo

# Ratified Design: backend

<!-- node: backend.services.pricing:subtotal -->
## subtotal
`subtotal(lines)` adds up price times quantity for every line, in cents.

<!-- node: backend.services.pricing:shipping_cost -->
## shipping_cost
`shipping_cost(subtotal_cents, express)` is 4.99 for standard delivery and 9.99 for express. Standard delivery is free when the goods cost 50.00 or more. Express is never free.

<!-- node: backend.services.inventory:reserve -->
## reserve
`reserve(conn, product_id, quantity)` lowers the stock by the quantity. An unknown product is a 404 error. A quantity below 1, or more than is in stock, is a 409 error and changes nothing.

<!-- node: backend.services.orders:cancel_order -->
## cancel_order
`cancel_order(conn, order_id)` cancels an order whose status is `placed` and puts its items back in stock. Any other order raises ValueError.

<!-- node: backend.services.payments:refund -->
## refund
`refund(conn, payment_id, amount_cents)` returns part or all of a payment. All refunds for one payment added together can never be more than the amount paid; anything over raises ValueError. When the whole payment has been returned, the order is marked as refunded.

<!-- node: backend.api.auth:verify_token -->
## verify_token
`verify_token(token, now)` returns the customer id for a correctly signed token. A token stops working 30 minutes after it was created. A wrong signature or an expired token returns None.

<!-- node: backend.api.routes:get_order -->
## get_order
`get_order(conn, customer_id, order_id)` shows an order to the customer who placed it. An order that does not exist, or that belongs to someone else, is a 404 error.
