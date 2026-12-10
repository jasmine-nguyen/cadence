"""The goal-readiness estimate (`backend/goal_readiness.py`): plain code, no Claude, no database.

Seam: `estimate_ready(goal)`, the parsed onboarding goal (`goal_from_onboarding`'s shape) in, {readyDate, weeksLate,
tooFar, fasterPace, smallerGoal} out. Starting levels: 20 running minutes a week for a new runner, else 20 + 10 per
run a week now (up to 50). The 5K level is what a balanced plan reaches in week 10 from 20 minutes.
"""

from datetime import date, timedelta

import pytest

from backend.goal_readiness import estimate_ready, weekly_run_minutes
from tests.support.plan_goals import sample_goal

NEW_RUNNER = {"ability": "new", "runs_per_week_now": 0}


FITS = [
    # Getting back with 2 runs a week starts at 40 min: a balanced plan reaches 5K in week 5, well before week 10.
    (sample_goal(), {"readyDate": "2026-12-27", "weeksLate": 0, "tooFar": False}),
    # A new runner at 20 min reaches 5K on a balanced plan in week 10: exactly her goal date's week.
    (sample_goal(**NEW_RUNNER), {"readyDate": "2027-01-31", "weeksLate": 0, "tooFar": False}),
    # Building the habit has no level to reach: nothing to warn about.
    (sample_goal(**NEW_RUNNER, goal_type="habit"), {"readyDate": None, "weeksLate": 0, "tooFar": False}),
]


def test_a_gentle_pace_that_misses_the_date_is_late_with_choices_and_a_pace_that_makes_it_is_not():
    for goal, expected in FITS:
        reply = estimate_ready(goal)
        assert {key: reply[key] for key in expected} == expected, goal
        assert (reply["fasterPace"], reply["smallerGoal"]) == (None, None), goal

    goal = sample_goal(**NEW_RUNNER, progression="habit")

    reply = estimate_ready(goal)

    # Habit's half-speed rise and hold weeks take roughly twice the 10 weeks a balanced plan needs.
    assert 9 <= reply["weeksLate"] <= 13
    ready_week = goal["weeks_total"] + reply["weeksLate"]
    assert reply["readyDate"] == (date(2026, 11, 23) + timedelta(weeks=ready_week, days=-1)).isoformat()
    assert reply["tooFar"] is False
    assert reply["fasterPace"] == "goal_date"  # reaches 5K in week 10, as balanced does
    assert reply["smallerGoal"] == "habit"  # a 5K's smaller goal: the habit goal always fits


def test_habit_holds_every_third_week_and_other_paces_deload_every_fourth():
    habit = weekly_run_minutes(20, "habit", 7)
    balanced = weekly_run_minutes(20, "balanced", 5)

    assert habit[2] == habit[1] and habit[5] == habit[4]  # weeks 3 and 6 add nothing
    assert habit[3] == pytest.approx(habit[2] * 1.10)  # week 4 rises, by habit's under-an-hour 10%
    assert balanced[3] == balanced[2] and balanced[4] == pytest.approx(balanced[3] * 1.20)


def test_a_late_10k_offers_the_5k_only_when_the_5k_fits_the_date():
    # A new runner's 10K at the gentle pace is ready in week 25; her 5K at that pace in week 19, at balanced in 10.
    goal = sample_goal(**NEW_RUNNER, goal_type="10k", progression="habit")

    five_k_fits = estimate_ready({**goal, "target_date": "2027-04-11", "weeks_total": 20})
    nothing_smaller = estimate_ready({**goal, "target_date": "2027-03-14", "weeks_total": 16})

    assert (five_k_fits["weeksLate"], five_k_fits["smallerGoal"], five_k_fits["fasterPace"]) == (5, "5k", "goal_date")
    assert (nothing_smaller["weeksLate"], nothing_smaller["smallerGoal"]) == (9, None)
