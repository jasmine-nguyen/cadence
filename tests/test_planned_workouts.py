"""Plan weeks (`backend/planned_workouts.py`): which plan week a date falls in.

Seam: `plan_week(start, day)`, week 1 being the 7 days from the plan's start.
"""

from datetime import date

import pytest

from backend.planned_workouts import plan_week

START = date(2026, 11, 23)  # a Monday

PLAN_WEEK_CASES = {
    "start_date": (date(2026, 11, 23), 1),
    "seventh_day": (date(2026, 11, 29), 1),
    "eighth_day": (date(2026, 11, 30), 2),
    "a_later_week": (date(2027, 1, 12), 8),
    "day_before_the_start": (date(2026, 11, 22), 0),
}


@pytest.mark.parametrize("day, week", PLAN_WEEK_CASES.values(), ids=PLAN_WEEK_CASES)
def test_a_date_falls_in_the_plan_week_counted_in_7_days_from_the_start(day, week):
    assert plan_week(START, day) == week
