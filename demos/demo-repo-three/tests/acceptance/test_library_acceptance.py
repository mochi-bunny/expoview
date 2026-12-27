"""Acceptance tests written from .review/ought/*.md."""

from datetime import date

from lending.loans import next_reader, renew
from notices.reminders import needs_reminder


# revsurf: node=lending.loans:next_reader
def test_next_reader_is_the_longest_waiting() -> None:
    waiting = ["Ana", "Ben", "Cy"]
    assert next_reader(waiting) == "Ana", "the first person in the queue should be next"
    assert waiting == ["Ben", "Cy"]
    assert next_reader([]) is None


# revsurf: node=lending.loans:renew
def test_renew_twice_only() -> None:
    assert renew(date(2026, 3, 1), 0) == date(2026, 3, 8)
    assert renew(date(2026, 3, 8), 1) == date(2026, 3, 15)
    try:
        renew(date(2026, 3, 15), 2)
    except ValueError:
        return
    raise AssertionError("expected ValueError on the third renewal")


# revsurf: node=notices.reminders:needs_reminder
def test_needs_reminder_in_last_two_days() -> None:
    due = date(2026, 3, 10)
    assert not needs_reminder(due, date(2026, 3, 7))
    assert needs_reminder(due, date(2026, 3, 8))
    assert needs_reminder(due, due)
    assert not needs_reminder(due, date(2026, 3, 11))
