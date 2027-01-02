"""Tests for backend/goal_date_estimate.py: roughly when a plan at her chosen pace would be ready for its goal."""

from datetime import date, timedelta

import pytest

from backend import goal_date_estimate
from backend.goal_date_estimate import estimate_ready_date
from tests.support.plan_goals import sample_goal

START = date(2026, 11, 23)  # sample_goal's first Monday
FIRST_SUNDAY = "2026-11-29"
LATEST_TARGET = "2027-05-23"  # start + 26 weeks − 1 day


def _goal(goal_type, progression, ability, runs_per_week_now, target_date):
    return sample_goal(goal_type=goal_type, progression=progression, ability=ability,
                       runs_per_week_now=runs_per_week_now, target_date=target_date)


def _later_or_never(ready_by):
    """A ready date to compare, with "not within 26 weeks" counted as later than any date."""
    return date.max if ready_by is None else date.fromisoformat(ready_by)


def test_a_gentle_pace_is_ready_later_than_a_quicker_one_and_a_date_too_soon_says_how_late_and_what_go_faster_gives():
    # A new runner's 5K one week out can't be reached at any pace: Go gently (habit, with its more frequent deloads and
    # gentler rise) is ready later than Balanced, and the estimate says how many weeks late and what the next quicker pace gives.
    habit = estimate_ready_date(_goal("5k", "habit", "new", 0, FIRST_SUNDAY))
    balanced = estimate_ready_date(_goal("5k", "balanced", "new", 0, FIRST_SUNDAY))

    assert (habit["start_date"], habit["latest_target_date"]) == (START.isoformat(), LATEST_TARGET)
    assert habit["fits"] is False and balanced["fits"] is False
    assert _later_or_never(habit["ready_by"]) > _later_or_never(balanced["ready_by"])
    # Ready in week 20 at Go gently: 19 weeks after a goal date at the end of week 1.
    assert (habit["ready_by"], habit["weeks_late"]) == ("2027-04-11", 19)
    faster = habit["faster"]
    assert faster is not None and faster["progression"] in ("balanced", "goal_date")
    assert _later_or_never(faster["ready_by"]) < _later_or_never(habit["ready_by"])
    assert faster["fits"] is False

    # The quickest pace has nothing faster to offer.
    assert estimate_ready_date(_goal("5k", "goal_date", "new", 0, FIRST_SUNDAY))["faster"] is None

    # A date the pace reaches in time fits: nothing late, and the ready date is on or before it.
    roomy = estimate_ready_date(_goal("5k", "balanced", "getting-back", 3, LATEST_TARGET))
    assert (roomy["fits"], roomy["weeks_late"]) == (True, 0)
    # 60 min a week to 100 and a 20-min longest run to 45, deloading in week 4: week 7, ready the goal week's Sunday.
    assert roomy["ready_by"] == "2027-01-17"

    # Build the habit (goal type) has no level to reach, so any date fits, even the first week's Sunday.
    habit_goal = estimate_ready_date(_goal("habit", "habit", "new", 0, FIRST_SUNDAY))
    assert (habit_goal["fits"], habit_goal["weeks_late"]) == (True, 0)


# [A1] The week-by-week steps, with the tunable guesses pinned here so the stepping itself is what's checked:
# a 50-min start (so a longest run of 16.7), the pace's rise each week, the deload weeks adding nothing, the goal
# week counted after both the week's level and the goal run are within reach.
@pytest.mark.parametrize("goal_min, goal_run_min, progression, weeks", [
    (60, 1, "balanced", 4),   # 50 → 58 → 66.7: reached in week 3, ready in week 4
    (60, 1, "habit", 5),      # 50 → 55, week 3 deloads, week 4 rebounds to 60.5: ready in week 5
    (50, 1, "habit", 2),      # already at the level: only the goal week
    # Week 3 has the minutes, but its longest run (26.7) allows 31.7; week 4 deloads, week 5 (31.7) allows 36.7.
    (60, 35, "balanced", 6),
])
def test_weeks_to_goal_rises_at_the_paces_rate_and_waits_for_the_goal_run_to_be_within_reach(
        monkeypatch, goal_min, goal_run_min, progression, weeks):
    _pin_week(monkeypatch, goal_run_min, goal_min)
    assert goal_date_estimate.weeks_to_goal(goal_run_min, progression, 50 * 60, 50 / 3) == weeks


# Mid-plan (a pace change): the weeks keep the plan's own numbers, so deload weeks fall where the plan has
# them, and the answer is the plan week she's ready in.
@pytest.mark.parametrize("progression, first_week, weeks", [
    ("balanced", 1, 6),   # 50 → 58 → 66.7, week 4 deloads, 76.7 in week 5: ready week 6
])
def test_weeks_to_goal_from_a_mid_plan_week_counts_the_plans_own_weeks(monkeypatch, progression, first_week, weeks):
    _pin_week(monkeypatch, 1, 72)
    assert goal_date_estimate.weeks_to_goal(1, progression, 50 * 60, 50 / 3, first_week) == weeks


def _pin_week(monkeypatch, goal_run_min, week_min):
    """The week a goal run of `goal_run_min` running minutes needs before it, pinned to `week_min`."""
    monkeypatch.setattr(goal_date_estimate, "WEEK_SHARE", week_min / goal_run_min)


def _pinned(monkeypatch, weeks_by_pace):
    """Make each pace ready in a fixed number of weeks (None: past 26), so the date sums are what's checked."""
    monkeypatch.setattr(goal_date_estimate, "weeks_to_goal",
                        lambda goal_run_min, progression, *_: weeks_by_pace[progression])


# [A3] The ready date is that week's Sunday; a goal date on it fits, a day earlier is a week late, and weeks late
# round up to whole weeks. Past 26 weeks it's at least the weeks to the latest date and one more.
@pytest.mark.parametrize("weeks, target, fits, weeks_late", [
    (10, "2027-01-23", False, 2),   # a week and a day: rounds up
    (None, LATEST_TARGET, False, 1),
])
def test_a_goal_date_on_the_ready_sunday_fits_and_one_earlier_counts_whole_weeks_late(
        monkeypatch, weeks, target, fits, weeks_late):
    _pinned(monkeypatch, {"habit": weeks, "balanced": weeks, "goal_date": weeks})
    estimate = estimate_ready_date(sample_goal(target_date=target))
    expected_ready = None if weeks is None else (START + timedelta(weeks=weeks, days=-1)).isoformat()
    assert (estimate["ready_by"], estimate["fits"], estimate["weeks_late"]) == (expected_ready, fits, weeks_late)
    assert estimate["faster"] is None  # every pace is ready the same week: nothing faster to offer


# [A4] Go faster offers the next quicker pace that's ready sooner, skipping one that isn't, with its own fit.
@pytest.mark.parametrize("weeks_by_pace, picked, faster", [
    ({"habit": 12, "balanced": 12, "goal_date": 10}, "habit", {"progression": "goal_date", "ready_by": "2027-01-31",
                                                                 "fits": True}),
    ({"habit": None, "balanced": 14, "goal_date": 12}, "habit", {"progression": "balanced", "ready_by": "2027-02-28",
                                                                   "fits": False}),
])
def test_go_faster_is_the_next_quicker_pace_ready_sooner(monkeypatch, weeks_by_pace, picked, faster):
    _pinned(monkeypatch, weeks_by_pace)
    estimate = estimate_ready_date(sample_goal(progression=picked, target_date="2027-01-31"))
    assert estimate["faster"] == faster


def test_a_slower_easy_pace_is_ready_later():
    goal = _goal("5k", "balanced", "getting-back", 3, LATEST_TARGET)

    at_10, at_13 = (estimate_ready_date(goal, pace)["ready_by"] for pace in (10, 13))

    assert at_10 == estimate_ready_date(goal)["ready_by"]  # 10 min a km is the guess without her own
    assert at_13 > at_10


def test_no_goal_date_always_fits_even_when_the_pace_never_gets_there(monkeypatch):
    # [A5] A plan without a goal date skips the step: nothing late, whatever the pace.
    _pinned(monkeypatch, {"habit": None, "balanced": None, "goal_date": None})
    estimate = estimate_ready_date(sample_goal(target_date=None))
    assert (estimate["ready_by"], estimate["fits"], estimate["weeks_late"]) == (None, True, 0)


# [A5] The pace sheet's guide mid-plan (a plan from Mon 16 Nov, real goal levels: 5K = a 100-min week and a 50-min run): the first
# re-planned week rises once from this week's minutes unless the plan's own week number makes it a deload, she's
# ready the week after reaching the level, a goal date on that Sunday fits, and a level never reached is late from
# the day after the last estimated week. A habit goal has no level: ready in the first re-planned week.
@pytest.mark.parametrize("goal_type, progression, this_week_min, longest_min, replan_from, target, expected", [
    ("5k", "balanced", 90, 42, "2026-12-07", "2026-12-20", (False, 1, "2026-12-27")),  # week 4 deloads: 90 held
    ("5k", "goal_date", 90, 42, "2026-12-07", "2026-12-20", (True, 0, "2026-12-20")),  # deloads only in week 5
    ("habit", "habit", 10, 10, "2026-12-14", "2026-12-20", (True, 0, "2026-12-20")),
    ("10k", "habit", 0, 0, "2026-11-30", "2027-01-31", (False, 18, None)),  # never: late to 31 May 2027
])
def test_a_pace_change_estimate_rises_from_this_weeks_minutes_in_the_plans_own_weeks(
        goal_type, progression, this_week_min, longest_min, replan_from, target, expected):
    plan = {"start_date": "2026-11-16", "target_date": target}
    estimate = goal_date_estimate.estimate_pace_change(
        plan, goal_type, {"week_total_run_min": this_week_min, "longest_run_run_min": longest_min},
        date.fromisoformat(replan_from), progression)
    assert (estimate["fits"], estimate["weeks_late"], estimate["ready_by"]) == expected
