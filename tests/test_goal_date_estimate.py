"""Tests for backend/goal_date_estimate.py: roughly when a plan at her chosen pace would be ready for its goal."""

import math
from datetime import date, timedelta

from backend.goal_date_estimate import estimate_ready_date
from tests.support.plan_goals import sample_goal

START = date(2026, 11, 23)  # sample_goal's first Monday
FIRST_SUNDAY = "2026-11-29"
LATEST_TARGET = "2027-05-23"  # start + 26 weeks − 1 day


def _goal(goal_type, progression, ability, runs_per_week_now, target_date):
    return sample_goal(goal_type=goal_type, progression=progression, ability=ability,
                       runs_per_week_now=runs_per_week_now, target_date=target_date,
                       weeks_total=math.ceil(((date.fromisoformat(target_date) - START).days + 1) / 7))


def _later_or_never(ready_by):
    """A ready date to compare, with "not within 26 weeks" counted as later than any date."""
    return date.max if ready_by is None else date.fromisoformat(ready_by)


def test_a_gentle_pace_is_ready_later_than_a_quicker_one_and_a_date_too_soon_says_how_late_and_what_go_faster_gives():
    # A new runner's 5K one week out can't be reached at any pace: Go gently (habit, with its hold weeks and gentler
    # rise) is ready later than Balanced, and the estimate says how many weeks late and what the next quicker pace gives.
    habit = estimate_ready_date(_goal("5k", "habit", "new", 0, FIRST_SUNDAY))
    balanced = estimate_ready_date(_goal("5k", "balanced", "new", 0, FIRST_SUNDAY))

    assert (habit["start_date"], habit["latest_target_date"]) == (START.isoformat(), LATEST_TARGET)
    assert habit["fits"] is False and balanced["fits"] is False
    assert _later_or_never(habit["ready_by"]) > _later_or_never(balanced["ready_by"])
    if habit["ready_by"] is not None:
        ready_by = date.fromisoformat(habit["ready_by"])
        assert ready_by.weekday() == 6  # the Sunday of the week she'd be ready
        assert habit["weeks_late"] == math.ceil((ready_by - date.fromisoformat(FIRST_SUNDAY)).days / 7) >= 1
    faster = habit["faster"]
    assert faster is not None and faster["progression"] in ("balanced", "goal_date")
    assert _later_or_never(faster["ready_by"]) < _later_or_never(habit["ready_by"])
    assert faster["fits"] is False

    # The quickest pace has nothing faster to offer.
    assert estimate_ready_date(_goal("5k", "goal_date", "new", 0, FIRST_SUNDAY))["faster"] is None

    # A date the pace reaches in time fits: nothing late, and the ready date is on or before it.
    roomy = estimate_ready_date(_goal("5k", "balanced", "getting-back", 3, LATEST_TARGET))
    assert (roomy["fits"], roomy["weeks_late"]) == (True, 0)
    assert roomy["ready_by"] is not None and roomy["ready_by"] <= LATEST_TARGET

    # Build the habit (goal type) has no level to reach, so any date fits, even the first week's Sunday.
    habit_goal = estimate_ready_date(_goal("habit", "habit", "new", 0, FIRST_SUNDAY))
    assert (habit_goal["fits"], habit_goal["weeks_late"]) == (True, 0)
