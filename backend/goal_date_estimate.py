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


def _held(week: int, progression: str) -> bool:
    """Whether plan week `week` adds no running time at `progression`: a deload or hold week."""
    return week % DELOAD_EVERY[progression] == 0 or is_hold_week(week, progression)


def weeks_to_goal(goal_type: str, progression: str, start_run_s: float, first_week: int = 1) -> int | None:
    """The plan week she's ready in (the week after the goal level is reached; weeks numbered from the plan's start),
    from `start_run_s` running seconds in plan week `first_week`, or None past MAX_WEEKS from there. Each week rises
    by the pace's weekly rise on `rebound_baselines`' baseline; hold weeks and deload weeks add nothing."""
    goal_s = GOAL_RUN_MIN[goal_type] * 60
    run_s, deload = {first_week: start_run_s}, {}
    for week in range(first_week, first_week + MAX_WEEKS - 1):
        if run_s[week] >= goal_s:
            return week + 1
        following = week + 1
        deload[following] = following % DELOAD_EVERY[progression] == 0
        if _held(following, progression):
            run_s[following] = run_s[week]
        else:
            baseline = rebound_baselines(run_s, following, deload, from_week=first_week + 1)[following]
            run_s[following] = weekly_rise_limit_s(baseline, progression)
    return None


def onboarding_start_s(ability: str, runs_per_week_now: int) -> int:
    """A new plan's first-week running seconds from her background, or from her current runs if that's more."""
    return max(START_RUN_MIN[ability], runs_per_week_now * START_RUN_MIN_PER_CURRENT_RUN) * 60


def _weeks_late(ready_by: date | None, target: date, latest: date) -> int:
    """Whole weeks from `target` to `ready_by`, at least 1 (None, past `latest`: counted from the day after it)."""
    return max(1, math.ceil(((ready_by or latest + timedelta(days=1)) - target).days / 7))


def _ready_by(goal: dict, progression: str, start: date) -> date | None:
    """The Sunday of the week she'd be ready at `progression`, or None past MAX_WEEKS."""
    if goal["goal_type"] not in GOAL_RUN_MIN:  # no level to reach: ready from the first week
        return start + timedelta(days=6)
    weeks = weeks_to_goal(goal["goal_type"], progression,
                          onboarding_start_s(goal["ability"], goal["runs_per_week_now"]))
    return None if weeks is None else start + timedelta(weeks=weeks, days=-1)


def estimate_pace_change(plan: dict, goal_type: str, this_week_run_min: int, replan_from: date,
                         progression: str) -> dict | None:
    """Whether changing the plan's pace to `progression` from `replan_from` (a plan week's first day) still makes its
    goal date: {fits, weeks_late, ready_by (a Sunday; None past MAX_WEEKS)}, or None without a goal date. The
    re-planned weeks rise from this week's planned running minutes (`this_week_run_min`, no deload rebound, as
    `plan_validation.check_pace_change` holds them); she's ready the week after the first one at the goal level."""
    if not plan["target_date"]:
        return None
    start, target = date.fromisoformat(plan["start_date"]), date.fromisoformat(plan["target_date"])
    first_week = (replan_from - start).days // 7 + 1
    if goal_type not in GOAL_RUN_MIN:  # no level to reach: ready from the first re-planned week
        ready_by = replan_from + timedelta(days=6)
    else:
        this_s = this_week_run_min * 60
        first_s = this_s if _held(first_week, progression) else weekly_rise_limit_s(this_s, progression)
        weeks = weeks_to_goal(goal_type, progression, first_s, first_week)
        ready_by = None if weeks is None else start + timedelta(weeks=weeks, days=-1)
    fits = ready_by is not None and ready_by <= target
    latest = replan_from + timedelta(weeks=MAX_WEEKS, days=-1)
    return {"fits": fits, "weeks_late": 0 if fits else _weeks_late(ready_by, target, latest),
            "ready_by": None if ready_by is None else ready_by.isoformat()}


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
    weeks_late = 0 if fits else _weeks_late(ready_by, target, latest)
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
