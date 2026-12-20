"""The week's run / strength / rest split (`backend/weekly_split.py`).

Seam: `check_weekly_split(run_days, strength_days)`. Rules: run days 1–4, strength days 0–5,
and run + strength days leave at least one rest day.
"""

from datetime import date

import pytest

from backend.weekly_split import (
    WeeklySplit, WeeklySplitError, check_weekly_split, days_in_first_week, first_week_split, read_weekly_split,
)
from tests.support.core_rows import new_id, plan_row, seed_user_with_plan


@pytest.mark.parametrize(
    "run_days, strength_days, rest_days",
    [(4, 0, 3), (1, 0, 6), (3, 2, 2), (4, 2, 1), (1, 5, 1)],
)
def test_a_week_with_at_least_one_rest_day_is_allowed(run_days, strength_days, rest_days):
    split = check_weekly_split(run_days, strength_days)

    assert split == WeeklySplit(run_days=run_days, strength_days=strength_days)
    assert split.rest_days == rest_days


@pytest.mark.parametrize(
    "run_days, strength_days, problems",
    [
        (7, 0, ["rest day"]),
        (4, 3, ["rest day"]),
        (5, 0, ["run days"]),  # more than 4 can't avoid three runs in a row
        (0, 3, ["run days"]),
        (4, -1, ["strength days"]),
        (4.5, 0, ["run days"]),
        (True, 0, ["run days"]),
        (4, "1", ["strength days"]),
        (0, 7, ["run days", "rest day"]),  # every problem is reported together
    ],
)
def test_an_impossible_week_is_refused_naming_each_problem(run_days, strength_days, problems):
    with pytest.raises(WeeklySplitError) as error:
        check_weekly_split(run_days, strength_days)

    message = str(error.value)
    assert message.startswith("weekly split: ")
    for problem in problems:
        assert problem in message
    assert isinstance(error.value, ValueError)


def test_read_returns_the_users_current_plan_even_when_paused_and_ignores_other_users_and_old_plans(backend_db):
    # [A1] Seam: `read_weekly_split(database, user_id)` on local SQLite and the fake Turso.
    database = backend_db[0]
    jas, paused_id = seed_user_with_plan(database, status="paused", days_per_week=2, strength_days_per_week=3)
    other, other_id = seed_user_with_plan(database, days_per_week=4, strength_days_per_week=1)
    database.batch([
        plan_row(new_id(), jas, status="replaced"),
        plan_row(new_id(), jas, status="finished", days_per_week=6, strength_days_per_week=1),
    ])

    assert read_weekly_split(database, jas) == WeeklySplit(run_days=2, strength_days=3)
    assert read_weekly_split(database, other) == WeeklySplit(run_days=4, strength_days=1)
    assert read_weekly_split(database, new_id()) is None


# A short week 1 (a mid-week start, Monday to Sunday weeks): runs and strength scaled to its days, at least one run,
# and a rest day left once there are 2 or more days (strength trimmed first). A Monday start keeps the split.
@pytest.mark.parametrize("split, first_day, expected", [
    ((4, 2), date(2026, 11, 30), (4, 2)),  # Monday: 7 days
    ((4, 2), date(2026, 12, 1), (3, 1)),  # Tuesday: 6 days
    ((4, 1), date(2026, 12, 3), (2, 0)),  # Thursday: 4 days
    ((3, 3), date(2026, 12, 3), (2, 1)),
    ((4, 2), date(2026, 12, 5), (1, 0)),  # Saturday: 2 days, one of them rest
    ((1, 5), date(2026, 12, 5), (1, 0)),  # 1 run and 1 strength would leave no rest day: strength goes
    ((4, 0), date(2026, 12, 6), (1, 0)),  # Sunday: 1 day, still a run
], ids=["monday", "tuesday", "thursday", "thursday_3_3", "saturday", "saturday_strength_trimmed", "sunday"])
def test_a_short_first_week_gets_its_share_of_the_split(split, first_day, expected):
    short = first_week_split(WeeklySplit(*split), days_in_first_week(first_day))

    assert (short.run_days, short.strength_days) == expected
