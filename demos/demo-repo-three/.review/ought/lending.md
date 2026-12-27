Design-Version: v1
Ratified-By: demo

# Ratified Design: lending

<!-- node: lending.loans:due_date -->
## due_date
`due_date(borrowed)` is 21 days after the book was borrowed.

<!-- node: lending.loans:renew -->
## renew
`renew(due, renewals)` moves the due date 7 days later. A loan can be renewed twice; a third renewal raises ValueError.

<!-- node: lending.loans:next_reader -->
## next_reader
`next_reader(waiting)` removes and returns the person who has waited longest. New people join at the end of the list. An empty list returns None.

<!-- node: lending.fees:late_fee -->
## late_fee
`late_fee(days_late)` charges 0.25 for each day late, up to a maximum of 10. A book returned on time costs nothing.
