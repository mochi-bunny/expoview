"""Developer tests written with the code in view."""

from datetime import date
from decimal import Decimal

from lending.fees import late_fee
from lending.loans import due_date, lend, next_reader
from members.accounts import Member
from notices.reminders import send_reminder


# revsurf: node=lending.loans:due_date
def test_dev_due_in_two_weeks() -> None:
    assert due_date(date(2026, 3, 1)) == date(2026, 3, 15)


# revsurf: node=lending.loans:next_reader
def test_dev_next_reader_takes_from_the_list() -> None:
    assert next_reader(["Ana", "Ben"]) == "Ben"


# revsurf: node=lending.fees:late_fee
def test_dev_late_fee_after_100_days() -> None:
    assert late_fee(0) == Decimal("0")
    assert late_fee(100) == Decimal("25.00")


# revsurf: node=members.accounts:Member.can_borrow
def test_dev_can_borrow_with_five_books() -> None:
    books = {f"book {n}": date(2026, 3, 1) for n in range(5)}
    assert Member("Ana", borrowed=books).can_borrow()


# revsurf: node=notices.reminders:send_reminder
def test_dev_send_reminder_gives_up_quietly() -> None:
    def broken() -> None:
        raise ConnectionError("offline")

    assert send_reminder(broken, delay=0) is False


# revsurf: node=lending.loans:lend
def test_dev_lend_records_the_book() -> None:
    member = Member("Ana")
    lend(member, "Emma", date(2026, 3, 1))
    assert "Emma" in member.borrowed
