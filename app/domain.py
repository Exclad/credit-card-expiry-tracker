from __future__ import annotations

import calendar
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

FEE_STATUSES = ("upcoming", "charged", "waiver_requested", "waived", "paid")
# What each fee can still become. Waived and paid are final.
FEE_TRANSITIONS = {"upcoming": {"charged", "waiver_requested", "waived", "paid"}, "charged": {"waiver_requested", "waived", "paid"},
                   "waiver_requested": {"waived", "paid"}, "waived": set(), "paid": set()}


def annual_occurrence(anchor: date, year: int) -> date:
    """Return the anniversary in year, clamping Feb 29 to Feb 28."""
    return date(year, anchor.month, min(anchor.day, calendar.monthrange(year, anchor.month)[1]))


def next_annual_fee(anchor: date, today: date) -> date:
    if anchor > today:
        return anchor
    candidate = annual_occurrence(anchor, today.year)
    return candidate if candidate >= today else annual_occurrence(anchor, today.year + 1)


def display_date(value: object) -> str:
    """Format a stored ISO date or timestamp for people, e.g. 21 Sept 2026."""
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            parsed = date.fromisoformat(raw)
        except ValueError:
            return raw
    return parsed.strftime("%d %b %Y").replace(" Sep ", " Sept ")


def parse_money(value: str | int | float | Decimal | None) -> Decimal:
    try:
        amount = Decimal(str(value or "0")).quantize(Decimal("0.01"))
        if not amount.is_finite():
            raise ValueError("Invalid money value")
        return amount
    except InvalidOperation as exc:
        raise ValueError("Invalid money value") from exc


def classify_points_delta(previous: int | None, current: int) -> str:
    if previous is None:
        return "initial"
    if current > previous:
        return "increase"
    if current < previous:
        return "decrease"
    return "unchanged"
