"""Roughly when a new plan at her chosen pace would be ready for its goal, so onboarding can say so before the build
when that's after her goal date. Plain code, no Claude.

A guide only: the coach still picks the real starting volume and the build follows the pace's rules
(`plan_validation`), so the built plan's own end date is what the app shows afterwards. The run cap (`max_run_min`)
isn't modelled. Her background is health-adjacent data: never log the inputs.
"""

import math
from datetime import date, timedelta

from backend.plan_generation import MAX_WEEKS
from backend.plan_validation import (
    DELOAD_EVERY, PROGRESSIONS, is_hold_week, rebound_baselines, weekly_rise_limit_s,
)

# The guesses the estimate rests on, in weekly running minutes (walks left out). Tune them against a real build's
# first and goal weeks. Her start: by background, or her current runs if that's more.
START_RUN_MIN = {"new": 30, "occasional": 45, "getting-back": 60}
START_RUN_MIN_PER_CURRENT_RUN = 20
# What a week holds once she's ready for each goal. Build the habit has no level to reach, so it always fits.
GOAL_RUN_MIN = {"5k": 90, "10k": 150}


def weeks_to_goal(goal_type: str, ability: str, runs_per_week_now: int, progression: str) -> int | None:
    """Plan weeks until she's ready, the goal week included (the week after the goal level is reached), or None when
    that's past MAX_WEEKS. Each week rises by the pace's weekly rise on `rebound_baselines`' baseline; hold weeks and
    deload weeks add nothing."""
    goal_s = GOAL_RUN_MIN[goal_type] * 60
    start_min = max(START_RUN_MIN[ability], runs_per_week_now * START_RUN_MIN_PER_CURRENT_RUN)
    run_s, deload = {1: start_min * 60}, {}
    for week in range(1, MAX_WEEKS):
        if run_s[week] >= goal_s:
            return week + 1
        following = week + 1
        deload[following] = following % DELOAD_EVERY[progression] == 0
        if deload[following] or is_hold_week(following, progression):
            run_s[following] = run_s[week]
        else:
            baseline = rebound_baselines(run_s, following, deload)[following]
            run_s[following] = weekly_rise_limit_s(baseline, progression)
    return None


def _ready_by(goal: dict, progression: str, start: date) -> date | None:
    """The Sunday of the week she'd be ready at `progression`, or None past MAX_WEEKS."""
    if goal["goal_type"] not in GOAL_RUN_MIN:  # no level to reach: ready from the first week
        return start + timedelta(days=6)
    weeks = weeks_to_goal(goal["goal_type"], goal["ability"], goal["runs_per_week_now"], progression)
    return None if weeks is None else start + timedelta(weeks=weeks, days=-1)


def estimate_ready_date(goal: dict) -> dict:
    """When the plan for `goal` (as `plan_generation.goal_from_onboarding` returns it) would be ready, and whether
    that's by its target date (`target_date` None when she picked no date: it always fits, 0 weeks late): {start_date, latest_target_date, ready_by (None past 26 weeks), fits, weeks_late,
    faster}. `weeks_late` counts whole weeks after the target date (past 26 weeks: at least the weeks to the latest
    date and one more). `faster` is the next quicker pace that's ready sooner ({progression, ready_by, fits}), or None.
    """
    start = date.fromisoformat(goal["start_date"])
    latest = start + timedelta(weeks=MAX_WEEKS, days=-1)
    target = date.fromisoformat(goal["target_date"]) if goal.get("target_date") else None

    def outcome(progression):
        ready_by = _ready_by(goal, progression, start)
        fits = target is None or (ready_by is not None and ready_by <= target)
        return ready_by, fits

    ready_by, fits = outcome(goal["progression"])
    weeks_late = 0 if fits else max(1, math.ceil(((ready_by or latest + timedelta(days=1)) - target).days / 7))
    faster = None
    for progression in PROGRESSIONS[PROGRESSIONS.index(goal["progression"]) + 1:]:
        quicker_by, quicker_fits = outcome(progression)
        if quicker_by is not None and (ready_by is None or quicker_by < ready_by):
            faster = {"progression": progression, "ready_by": quicker_by.isoformat(), "fits": quicker_fits}
            break
    return {
        "start_date": start.isoformat(), "latest_target_date": latest.isoformat(),
        "ready_by": None if ready_by is None else ready_by.isoformat(), "fits": fits, "weeks_late": weeks_late,
        "faster": faster,
    }
