"""Library members and their accounts."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from lending import loans


@dataclass
class Member:
    """Someone who can borrow books."""

    name: str
    owed: Decimal = Decimal("0")
    borrowed: dict[str, date] = field(default_factory=dict)

    def can_borrow(self) -> bool:
        """Check whether the member may take another book."""
        return len(self.borrowed) <= 5 and self.owed < Decimal("10")

    def due_dates(self) -> dict[str, date]:
        """List when each borrowed book is due."""
        return {title: loans.due_date(day) for title, day in self.borrowed.items()}
