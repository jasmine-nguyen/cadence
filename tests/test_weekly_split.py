"""The week's run / strength / rest split (`backend/weekly_split.py`).

Seam: `check_weekly_split(run_days, strength_days)`. Rules: run days 1–6, strength days 0–5,
and run + strength days leave at least one rest day.
"""

import pytest

from backend.weekly_split import WeeklySplit, WeeklySplitError, check_weekly_split


@pytest.mark.parametrize(
    "run_days, strength_days, rest_days",
    [(4, 0, 3), (1, 0, 6), (3, 2, 2), (6, 0, 1), (1, 5, 1)],
)
def test_a_week_with_at_least_one_rest_day_is_allowed(run_days, strength_days, rest_days):
    split = check_weekly_split(run_days, strength_days)

    assert split == WeeklySplit(run_days=run_days, strength_days=strength_days)
    assert split.rest_days == rest_days


@pytest.mark.parametrize(
    "run_days, strength_days, problems",
    [
        (7, 0, ["rest day"]),
        (5, 2, ["rest day"]),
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
