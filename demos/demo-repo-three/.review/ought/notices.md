Design-Version: v1
Ratified-By: demo

# Ratified Design: notices

<!-- node: notices.reminders:send_reminder -->
## send_reminder
`send_reminder(send, attempts=3, delay=1.0)` makes 3 attempts in total with exponential backoff, and re-raises the final error if they all fail.

<!-- node: notices.reminders:needs_reminder -->
## needs_reminder
`needs_reminder(due, today)` is true from 2 days before the due date up to and including the due date.
