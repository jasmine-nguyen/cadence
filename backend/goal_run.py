"""What a plan builds to: the goal run in running minutes at her own easy pace, and what she needs the week before it.

Her pace is worked out from her finished easy runs' distance and planned steps. Plain code, no Claude. Why these
numbers: docs/running-plan-research.md. Her pace is health-adjacent data: never print or log it.
"""

from datetime import date, timedelta
from statistics import median

from backend.db import Database
from backend.plan_validation import SINGLE_RUN_RISE, rise_limit
from backend.planned_workouts import EASY_SESSION_TYPES, RUNS_TABLE, parse_steps, run_step_minutes

DEFAULT_EASY_MIN_PER_KM = 10  # without enough finished runs to tell
RUNNING_KM = {"5k": 5, "10k": 6.5}  # how far she runs: a 10K is run 3 min, walk 2 min, so about 6.5 km is running
WEEK_SHARE = 2  # the running minutes a week needs before the goal week: about twice the goal run's
LONGEST_STRETCH_GAP_MIN = 10  # a 5K has no walk breaks: her longest stretch before it may be this much shorter

PACE_DAYS = 60  # finished runs this recent say how fast she runs now...
PACE_RUNS = 5  # ...from the newest this many...
MIN_PACE_RUNS = 2  # ...and at least this many, so one bad distance can't set her plan
# COROS gives a run's whole distance, not its running part: the planned walks are taken out at a usual walking pace.
WALK_MIN_PER_KM = 15
DURATION_SLACK = 0.1  # a run cut short or stretched by more than this share didn't follow its planned steps
EASY_MIN_PER_KM_RANGE = (4, 20)  # outside it the distance or time is wrong


def _running_min_per_km(row: dict) -> float | None:
    """A finished run's pace in its run steps, never slower than the whole run's; None when it can't be told."""
    parsed = parse_steps(row["steps_json"])
    km, minutes = row["actual_distance_km"], (row["actual_duration_seconds"] or 0) / 60
    if parsed is None or not km or not parsed[1] or abs(minutes - parsed[1]) > parsed[1] * DURATION_SLACK:
        return None
    steps, planned = parsed
    run_min = run_step_minutes(steps)
    run_km = km - (planned - run_min) / WALK_MIN_PER_KM
    whole_run = minutes / km
    pace = min(run_min / run_km, whole_run) if run_min > 0 and run_km > 0 else whole_run
    low, high = EASY_MIN_PER_KM_RANGE
    return pace if low <= pace <= high else None


def read_easy_min_per_km(database: Database, user_id: str, today: date) -> float | None:
    """Her easy running pace in minutes a km: the middle of her newest finished easy plan runs', or None with too few."""
    rows = database.execute(
        f"SELECT steps_json, actual_distance_km, actual_duration_seconds FROM {RUNS_TABLE}"
        " WHERE user_id = ? AND status = 'completed' AND scheduled_date BETWEEN ? AND ?"
        f" AND session_type IN ({', '.join('?' * len(EASY_SESSION_TYPES))}) ORDER BY scheduled_date DESC",
        (user_id, (today - timedelta(days=PACE_DAYS)).isoformat(), today.isoformat(), *EASY_SESSION_TYPES))
    paces = [pace for row in rows if (pace := _running_min_per_km(row)) is not None][:PACE_RUNS]
    return round(median(paces), 1) if len(paces) >= MIN_PACE_RUNS else None


def goal_run_minutes(goal_type: str, easy_min_per_km: float | None) -> int | None:
    """The goal run's running minutes at her easy pace (None: `DEFAULT_EASY_MIN_PER_KM`); None for a habit goal,
    which has no goal run."""
    if goal_type not in RUNNING_KM:
        return None
    return round(RUNNING_KM[goal_type] * (easy_min_per_km or DEFAULT_EASY_MIN_PER_KM))


def goal_run_targets(goal_type: str, progression: str, easy_min_per_km: float | None) -> dict:
    """The coach's `goal_run`: the goal and, unless it's a habit, her easy pace and whether it was measured, the goal
    run's running minutes, and the longest run, longest stretch without walking (5K only) and week she needs before
    the goal week, in running minutes."""
    minutes = goal_run_minutes(goal_type, easy_min_per_km)
    if minutes is None:
        return {"goal_type": goal_type}
    longest = next(length for length in range(1, minutes + 1)
                   if rise_limit(length, SINGLE_RUN_RISE[progression]) >= minutes)
    return {
        "goal_type": goal_type, "easy_min_per_km": easy_min_per_km or DEFAULT_EASY_MIN_PER_KM,
        "pace_measured": easy_min_per_km is not None, "run_min": minutes, "longest_run_min_before": longest,
        "longest_stretch_min_before": minutes - LONGEST_STRETCH_GAP_MIN if goal_type == "5k" else None,
        "week_run_min_before": minutes * WEEK_SHARE,
    }
