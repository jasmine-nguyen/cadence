"""Tests for backend/goal_date_estimate.py: roughly when a plan at her chosen pace would be ready for its goal."""

from datetime import date, timedelta

import pytest

from backend import goal_date_estimate
from backend.goal_date_estimate import estimate_ready_date
from backend.plan_validation import PROGRESSIONS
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
    # A new runner's 5K one week out can't be reached at any pace: Go gently (habit, with its hold weeks and gentler
    # rise) is ready later than Balanced, and the estimate says how many weeks late and what the next quicker pace gives.
    habit = estimate_ready_date(_goal("5k", "habit", "new", 0, FIRST_SUNDAY))
    balanced = estimate_ready_date(_goal("5k", "balanced", "new", 0, FIRST_SUNDAY))

    assert (habit["start_date"], habit["latest_target_date"]) == (START.isoformat(), LATEST_TARGET)
    assert habit["fits"] is False and balanced["fits"] is False
    assert _later_or_never(habit["ready_by"]) > _later_or_never(balanced["ready_by"])
    # With today's guesses Go gently never gets a new runner to 5K within 26 weeks: late at least from her goal date
    # (29 Nov) to the day after the latest date (24 May), 176 days, rounded up to 26 weeks.
    assert (habit["ready_by"], habit["weeks_late"]) == (None, 26)
    faster = habit["faster"]
    assert faster is not None and faster["progression"] in ("balanced", "goal_date")
    assert _later_or_never(faster["ready_by"]) < _later_or_never(habit["ready_by"])
    assert faster["fits"] is False

    # The quickest pace has nothing faster to offer.
    assert estimate_ready_date(_goal("5k", "goal_date", "new", 0, FIRST_SUNDAY))["faster"] is None

    # A date the pace reaches in time fits: nothing late, and the ready date is on or before it.
    roomy = estimate_ready_date(_goal("5k", "balanced", "getting-back", 3, LATEST_TARGET))
    assert (roomy["fits"], roomy["weeks_late"]) == (True, 0)
    # 60 min a week to 90 at the 10% rule, deloading in week 4: reached in week 7, ready the goal week's Sunday.
    assert roomy["ready_by"] == "2027-01-17"

    # Build the habit (goal type) has no level to reach, so any date fits, even the first week's Sunday.
    habit_goal = estimate_ready_date(_goal("habit", "habit", "new", 0, FIRST_SUNDAY))
    assert (habit_goal["fits"], habit_goal["weeks_late"]) == (True, 0)


# [A1] The week-by-week steps, with the tunable guesses pinned here so the stepping itself is what's checked:
# a 50-min start, the pace's rise each week, habit's hold week (3) and the deload weeks adding nothing, the goal
# week counted after the level is reached, and None once that's past 26 weeks.
@pytest.mark.parametrize("goal_min, progression, weeks", [
    (60, "balanced", 3),   # 50 → 60 (+20% under an hour): reached in week 2, ready in week 3
    (60, "habit", 6),      # 50 → 55, week 3 holds, week 4 deloads, week 5 rebounds to 60.5: ready in week 6
    (72, "balanced", 6),   # 50 → 60 → 66, week 4 deloads, 72.6 in week 5
    (72, "goal_date", 5),  # deloads only in week 5: 72.6 in week 4, so the goal date pace is a week quicker
    (50, "habit", 2),      # already at the level: only the goal week
    (5000, "goal_date", None),  # never within 26 weeks
])
def test_weeks_to_goal_rises_at_the_paces_rate_and_hold_and_deload_weeks_add_nothing(
        monkeypatch, goal_min, progression, weeks):
    monkeypatch.setattr(goal_date_estimate, "GOAL_RUN_MIN", {"5k": goal_min, "10k": goal_min})
    assert goal_date_estimate.weeks_to_goal("5k", progression, 50 * 60) == weeks


# Mid-plan (a pace change): the weeks keep the plan's own numbers, so deload and hold weeks fall where the plan has
# them, and the answer is the plan week she's ready in.
@pytest.mark.parametrize("progression, first_week, weeks", [
    ("balanced", 1, 6),   # 50 → 60 → 66, week 4 deloads, 72.6 in week 5: ready week 6
    ("balanced", 3, 8),   # 50 in week 3, week 4 deloads at once, 60 → 66 → 72.6 in week 7: ready week 8
    ("goal_date", 2, 7),  # 50 in week 2 → 60 → 66, week 5 deloads, 72.6 in week 6: ready week 7
])
def test_weeks_to_goal_from_a_mid_plan_week_counts_the_plans_own_weeks(monkeypatch, progression, first_week, weeks):
    monkeypatch.setattr(goal_date_estimate, "GOAL_RUN_MIN", {"5k": 72, "10k": 72})
    assert goal_date_estimate.weeks_to_goal("5k", progression, 50 * 60, first_week) == weeks


def test_more_running_now_or_a_quicker_pace_is_never_ready_later():
    # [A2] With the real guesses: a quicker pace or more current runs never pushes the ready week later.
    order = {None: 99}
    for goal_type in ("5k", "10k"):
        for ability in ("new", "occasional", "getting-back"):
            by_runs = [goal_date_estimate.weeks_to_goal(
                goal_type, "balanced", goal_date_estimate.onboarding_start_s(ability, runs)) for runs in range(8)]
            assert [order.get(w, w) for w in by_runs] == sorted(
                (order.get(w, w) for w in by_runs), reverse=True), (goal_type, ability)
            for runs in range(8):
                paces = [goal_date_estimate.weeks_to_goal(
                    goal_type, p, goal_date_estimate.onboarding_start_s(ability, runs)) for p in PROGRESSIONS]
                assert [order.get(w, w) for w in paces] == sorted(
                    (order.get(w, w) for w in paces), reverse=True), (goal_type, ability, runs)


def _pinned(monkeypatch, weeks_by_pace):
    """Make each pace ready in a fixed number of weeks (None: past 26), so the date sums are what's checked."""
    monkeypatch.setattr(goal_date_estimate, "weeks_to_goal",
                        lambda goal_type, progression, start_run_s, first_week=1: weeks_by_pace[progression])


# [A3] The ready date is that week's Sunday; a goal date on it fits, a day earlier is a week late, and weeks late
# round up to whole weeks. Past 26 weeks it's at least the weeks to the latest date and one more.
@pytest.mark.parametrize("weeks, target, fits, weeks_late", [
    (10, "2027-01-31", True, 0),    # ready on the target Sunday itself
    (10, "2027-01-30", False, 1),   # a day short
    (10, "2027-01-24", False, 1),   # exactly a week short
    (10, "2027-01-23", False, 2),   # a week and a day: rounds up
    (None, LATEST_TARGET, False, 1),
    (None, "2027-05-09", False, 3),  # two weeks before the latest date: at least 3 late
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
    ({"habit": None, "balanced": None, "goal_date": None}, "habit", None),
    ({"habit": 20, "balanced": 12, "goal_date": 12}, "balanced", None),
])
def test_go_faster_is_the_next_quicker_pace_ready_sooner(monkeypatch, weeks_by_pace, picked, faster):
    _pinned(monkeypatch, weeks_by_pace)
    estimate = estimate_ready_date(sample_goal(progression=picked, target_date="2027-01-31"))
    assert estimate["faster"] == faster


def test_no_goal_date_always_fits_even_when_the_pace_never_gets_there(monkeypatch):
    # [A5] A plan without a goal date skips the step: nothing late, whatever the pace.
    _pinned(monkeypatch, {"habit": None, "balanced": None, "goal_date": None})
    estimate = estimate_ready_date(sample_goal(target_date=None))
    assert (estimate["ready_by"], estimate["fits"], estimate["weeks_late"]) == (None, True, 0)


# [A5] The pace sheet's guide mid-plan (a plan from Mon 16 Nov, real goal levels: 5K = 90 running minutes): the first
# re-planned week rises once from this week's minutes unless the plan's own week number makes it a deload, she's
# ready the week after reaching the level, a goal date on that Sunday fits, and a level never reached is late from
# the day after the last estimated week. A habit goal has no level: ready in the first re-planned week.
@pytest.mark.parametrize("goal_type, progression, this_week_min, replan_from, target, expected", [
    ("5k", "balanced", 90, "2026-11-30", "2026-12-13", (True, 0, "2026-12-13")),   # week 3 → 99: ready week 4
    ("5k", "balanced", 90, "2026-11-30", "2026-12-12", (False, 1, "2026-12-13")),  # a day short: a week late
    ("5k", "balanced", 85, "2026-12-07", "2026-12-20", (False, 1, "2026-12-27")),  # week 4 deloads: 85 held
    ("5k", "goal_date", 85, "2026-12-07", "2026-12-20", (True, 0, "2026-12-20")),  # deloads only in week 5
    ("habit", "habit", 10, "2026-12-14", "2026-12-20", (True, 0, "2026-12-20")),
    ("5k", "balanced", 0, "2026-11-30", "2027-01-31", (False, 18, None)),  # never: late to 31 May 2027
])
def test_a_pace_change_estimate_rises_from_this_weeks_minutes_in_the_plans_own_weeks(
        goal_type, progression, this_week_min, replan_from, target, expected):
    plan = {"start_date": "2026-11-16", "target_date": target}
    estimate = goal_date_estimate.estimate_pace_change(
        plan, goal_type, this_week_min, date.fromisoformat(replan_from), progression)
    assert (estimate["fits"], estimate["weeks_late"], estimate["ready_by"]) == expected

