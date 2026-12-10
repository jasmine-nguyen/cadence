"""Roughly when a new plan would reach its goal at the picked pace (onboarding step 3's warning): plain code, no
Claude, no database. A guide only: the build still follows the pace's rules, and the built plan's own end date is
what the app shows afterwards.

The estimate grows her weekly running minutes from a starting level at the pace's weekly rise (`weekly_rise`) until
they reach the goal's level. Habit holds every `HABIT_HOLD_EVERY`th week (a deload may double as one, so it gets no
other); every other pace deloads every `DELOAD_EVERY`th week. A held or deload week adds nothing. The run cap is
ignored.
"""

from datetime import date, timedelta

from backend.plan_generation import MAX_WEEKS
from backend.plan_validation import HABIT_HOLD_EVERY, weekly_rise

# Her weekly running minutes in week 1: a new runner's, else this plus a step per run a week now, up to the top.
# Guesses: they only change the warning.
START_RUN_MIN = 20
START_STEP_PER_RUN_MIN = 10
START_RUN_MIN_TOP = 50
# The weekly running minutes each goal needs. From 20 min, a balanced plan reaches the 5K's in week 10 and the 10K's
# in week 11 (inside its 12 standard weeks: week 12 is a deload, so nothing can first be reached then). The habit goal
# has no level to reach.
GOAL_RUN_MIN = {"5k": 60, "10k": 75}
DELOAD_EVERY = 4  # the prompt deloads every 3–5 weeks
SMALLER_GOAL = {"10k": "5k", "5k": "habit"}
FASTER_PACE = {"habit": "goal_date"}  # balanced and goal_date share their limits: only habit has a faster one


def start_run_min(goal: dict) -> int:
    if goal["ability"] == "new":
        return START_RUN_MIN
    return min(START_RUN_MIN + START_STEP_PER_RUN_MIN * goal["runs_per_week_now"], START_RUN_MIN_TOP)


def weekly_run_minutes(start_min: float, progression: str, weeks: int) -> list[float]:
    """Weeks 1 to `weeks`' running minutes from `start_min` at `progression`: exact floats, not whole minutes."""
    under_hour, otherwise = weekly_rise(progression)
    hold_every = HABIT_HOLD_EVERY if progression == "habit" else DELOAD_EVERY
    minutes = [start_min]
    for week in range(2, weeks + 1):
        last = minutes[-1]
        minutes.append(last if week % hold_every == 0 else last * (1 + (under_hour if last < 60 else otherwise)))
    return minutes


def ready_week(goal_type: str, progression: str, start_min: float) -> int | None:
    """The first plan week at or over `goal_type`'s level, or None past `MAX_WEEKS` (or for the habit goal)."""
    if goal_type not in GOAL_RUN_MIN:
        return None
    weeks = weekly_run_minutes(start_min, progression, MAX_WEEKS)
    return next((week for week, minutes in enumerate(weeks, 1) if minutes >= GOAL_RUN_MIN[goal_type]), None)


def estimate_ready(goal: dict) -> dict:
    """{readyDate, weeksLate, tooFar, fasterPace, smallerGoal} for a parsed goal with a picked date (`weeks_total`).

    readyDate is the ready week's Sunday (null for the habit goal or past `MAX_WEEKS`); weeksLate how many weeks after
    the goal's last week it is. When late (or too far): fasterPace, a quicker pace that fits the date, and
    smallerGoal, a smaller goal that fits it at this pace; each null when there's none."""
    goal_type, progression, weeks_total = goal["goal_type"], goal["progression"], goal["weeks_total"]
    start_min = start_run_min(goal)

    def fits(goal_type, progression):
        week = ready_week(goal_type, progression, start_min)
        return goal_type not in GOAL_RUN_MIN or (week is not None and week <= weeks_total)

    week = ready_week(goal_type, progression, start_min)
    too_far = goal_type in GOAL_RUN_MIN and week is None
    late = too_far or (week is not None and week > weeks_total)
    faster, smaller = FASTER_PACE.get(progression), SMALLER_GOAL.get(goal_type)
    start = date.fromisoformat(goal["start_date"])
    return {
        "readyDate": None if week is None else (start + timedelta(weeks=week, days=-1)).isoformat(),
        "weeksLate": week - weeks_total if late and week is not None else 0,
        "tooFar": too_far,
        "fasterPace": faster if late and faster and fits(goal_type, faster) else None,
        "smallerGoal": smaller if late and smaller and fits(smaller, progression) else None,
    }
