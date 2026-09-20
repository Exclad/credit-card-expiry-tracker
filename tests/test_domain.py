from datetime import date
import pytest

from app.domain import annual_occurrence, next_annual_fee


def test_leap_day_anniversary_is_exact_when_possible_and_clamped_otherwise():
    anchor = date(2024, 2, 29)
    assert annual_occurrence(anchor, 2028) == date(2028, 2, 29)
    assert annual_occurrence(anchor, 2025) == date(2025, 2, 28)
    assert next_annual_fee(anchor, date(2025, 3, 1)) == date(2026, 2, 28)


def test_anniversary_today_is_not_skipped():
    assert next_annual_fee(date(2020, 9, 14), date(2026, 9, 14)) == date(2026, 9, 14)


def test_card_values_reject_negative_fee_and_invalid_calendar_fields(tracker):
    with pytest.raises(ValueError):
        tracker.save_card({"bank": "UOB", "name": "One", "annual_fee": "-1"})
    with pytest.raises(ValueError):
        tracker.save_card({"bank": "UOB", "name": "One", "annual_fee": "NaN"})
    with pytest.raises(ValueError):
        tracker.save_card({"bank": "UOB", "name": "One", "annual_fee": "1", "fee_month": "13"})
    with pytest.raises(ValueError):
        tracker.save_card({"bank": "UOB", "name": "One", "annual_fee": "1", "expiry_month": "0"})


def test_points_values_reject_blank_or_negative_values(tracker):
    with pytest.raises(ValueError):
        tracker.record_points("", 1, "web")
    with pytest.raises(ValueError):
        tracker.record_points("UNI$", -1, "web")
