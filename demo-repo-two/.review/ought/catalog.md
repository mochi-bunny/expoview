Design-Version: v1
Ratified-By: demo

# Ratified Design: catalog

<!-- node: catalog.stock:reserve -->
## reserve
`reserve(stock, sku, quantity)` removes the full quantity from stock and returns it. If there is not enough stock, it raises ValueError and leaves the stock unchanged.

<!-- node: catalog.stock:needs_reorder -->
## needs_reorder
`needs_reorder(stock, sku, minimum=10)` is true when fewer than the minimum number of units are left. An unknown product counts as having none.

<!-- node: catalog.search:find_products -->
## find_products
`find_products(names, query, limit=20)` returns names containing the query, ignoring upper and lower case, in alphabetical order, with at most 20 results. A blank query returns nothing.
