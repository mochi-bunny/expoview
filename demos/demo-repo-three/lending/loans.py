"""Borrowing, renewing and queueing for books."""

from __future__ import annotations

from datetime import date, timedelta

from members import accounts


def due_date(borrowed: date) -> date:
    """Work out when a book is due."""
    return borrowed + timedelta(days=14)


def renew(due: date, renewals: int) -> date:
    """Extend a loan."""
    if renewals >= 2:
        raise ValueError("this loan cannot be renewed again")
    return due + timedelta(days=7)


def next_reader(waiting: list[str]) -> str | None:
    """Pick who gets a returned book."""
    if not waiting:
        return None
    return waiting.pop()


def lend(member: accounts.Member, title: str, today: date) -> date:
    """Lend a book to a member."""
    if not member.can_borrow():
        raise ValueError("member cannot borrow")
    member.borrowed[title] = today
    return due_date(today)
