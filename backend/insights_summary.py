"""The Insights screen's reply (GET /insights), read-only from saved runs, and from saved GM2 sets for
`strength` (`backend/strength_progress.py`).

Weeks run Monday to Sunday around `today` (her local date). Each metric carries `dataReady`; a locked one is
`{"dataReady": False}` and the app shows it as a locked card. Distances stay km: the app writes them in her units.
Health data: values go into the reply only, never into logs or errors.
"""

from datetime import date, timedelta

from backend.db import Database
from backend.plan_validation import EASY_ONLY_REFUSED_TYPES
from backend.planned_workouts import (
    DONE_STATUS, MISSED_STATUS, RUNS_TABLE, read_current_plan, read_done_runs, read_plan_workouts,
)
from backend.recovery_signals import read_daily_signals, summarise_recovery
from backend.running_shoes import read_current_shoe, shoe_km
from backend.strength_progress import strength_insights
from backend.workout_steps import heart_rate_bands, read_heart_rate

RECOVERY_MIN_NIGHTS = 3  # saved days with resting HR or HRV before the recovery card unlocks
_NOT_EASY_INTENT = EASY_ONLY_REFUSED_TYPES  # meant to be hard: left out of the easy share
_LOCKED = {"dataReady": False}


def _streak(rows: list[dict]) -> int:
    """Plan runs done in a row, newest first: skipped and still-planned runs are passed over, a missed run ends it.
    `rows` must be oldest first, as `read_plan_workouts` returns them: the walk goes backwards from the newest."""
    streak = 0
    for row in reversed(rows):
        if row["status"] == MISSED_STATUS:
            break
        if row["status"] == DONE_STATUS:
            streak += 1
    return streak


def _consistency(database: Database, user_id: str, today: date, monday: date) -> dict:
    plan = read_current_plan(database, user_id)
    if not plan:
        return _LOCKED
    week = read_plan_workouts(database, user_id, plan["id"], monday.isoformat(), (monday + timedelta(days=6)).isoformat())
    counted = [row for row in week if row["status"] != "skipped"]  # a skipped day is a rest day
    to_today = read_plan_workouts(database, user_id, plan["id"], plan["start_date"], today.isoformat())
    return {
        "dataReady": True,
        "done": sum(row["status"] == DONE_STATUS for row in counted),
        "total": len(counted),
        "streak": _streak(to_today),
        # 1 means her first plan run is done: the app shows "first session logged".
        "doneInPlan": sum(row["status"] == DONE_STATUS for row in to_today),
    }


def _weekly_volume(database: Database, user_id: str, today: date, monday: date) -> dict:
    earlier = database.execute(
        f"SELECT 1 FROM {RUNS_TABLE} WHERE user_id = ? AND status = 'completed' AND scheduled_date < ?"
        " LIMIT 1",
        (user_id, monday.isoformat()))
    if not earlier:
        return _LOCKED
    first_monday = monday - timedelta(weeks=2)
    weeks = [0.0, 0.0, 0.0]  # two weeks ago, last week, this week
    for row in read_done_runs(database, user_id, first_monday.isoformat(), (monday + timedelta(days=6)).isoformat()):
        week = (date.fromisoformat(row["scheduled_date"]) - first_monday).days // 7
        weeks[week] += row["actual_distance_km"] or 0
    weeks = [round(km, 2) for km in weeks]
    this_week, last_week = weeks[2], weeks[1]
    return {
        "dataReady": True,
        "km": this_week,
        "lastWeekKm": last_week,
        # None when either week has no distance: the app says "none last wk" or "No runs yet this week".
        "deltaPct": round((this_week - last_week) / last_week * 100) if this_week and last_week else None,
        "weeks": weeks,
    }


def _easy_effort(database: Database, user_id: str, today: date, monday: date) -> dict:
    """Share of this week's easy-intent running time whose average heart rate is within her easy band. Hard
    sessions, benchmarks and runs without a heart rate or duration are left out. Locked with a `reason`:
    `no_heart_rate` without her heart-rate values (checked first), else `no_runs` with no such run this week."""
    bands = heart_rate_bands(read_heart_rate(database, user_id))
    if bands is None:
        return {**_LOCKED, "reason": "no_heart_rate"}
    runs = [row for row in read_done_runs(database, user_id, monday.isoformat(), today.isoformat())
            if row["session_type"] not in _NOT_EASY_INTENT
            and row["actual_avg_hr"] is not None and row["actual_duration_seconds"]]
    if not runs:
        return {**_LOCKED, "reason": "no_runs"}
    total = sum(row["actual_duration_seconds"] for row in runs)
    easy = sum(row["actual_duration_seconds"] for row in runs if row["actual_avg_hr"] <= bands["easy"][1])
    return {"dataReady": True, "pct": round(100 * easy / total)}


def _newest_value(days: list[dict], key: str):
    """The newest non-empty `key` among `days` (oldest first), else None."""
    return next((day[key] for day in reversed(days) if day[key] is not None), None)


def _recovery(database: Database, user_id: str, today: date) -> dict:
    """Latest resting HR and HRV (COROS sleep-HRV only) from the last 7 saved days, and readiness from the coach's
    own rule (`summarise_recovery`). Readiness is None without a value today or yesterday, never a stale answer."""
    days = read_daily_signals(database, user_id, today - timedelta(days=6), today)
    with_data = [day for day in days if day["rhr"] is not None or day["sleep_hrv"] is not None]
    if len(with_data) < RECOVERY_MIN_NIGHTS:
        return _LOCKED
    recent = {today.isoformat(), (today - timedelta(days=1)).isoformat()}
    readiness = None
    if any(day["date"] in recent for day in with_data):
        readiness = "take_it_easy" if summarise_recovery(days, today)["poor"] else "good_to_go"
    hrv = _newest_value(days, "sleep_hrv")
    return {"dataReady": True, "restHr": _newest_value(days, "rhr"), "hrv": None if hrv is None else round(hrv),
            "readiness": readiness}


def _shoe(database: Database, user_id: str) -> dict:
    """Her current pair and its km; locked before she adds one. The app compares it with her Settings limit."""
    shoe = read_current_shoe(database, user_id)
    if not shoe:
        return _LOCKED
    return {"dataReady": True, "name": shoe["name"], "km": shoe_km(database, user_id, shoe),
            "startDate": shoe["start_date"]}


def _benchmark(database: Database, user_id: str, today: date) -> dict:
    """Her latest saved 5-minute benchmark distance (whole metres) and the one before it (None with one result);
    locked before the first. Done benchmarks without a saved distance (the lap layout didn't match) are passed over."""
    rows = database.execute(
        f"SELECT benchmark_distance_metres FROM {RUNS_TABLE} WHERE user_id = ? AND status = 'completed'"
        " AND benchmark_distance_metres IS NOT NULL AND scheduled_date <= ?"
        " ORDER BY scheduled_date DESC, actual_started_at DESC, id LIMIT 2",
        (user_id, today.isoformat()))
    if not rows:
        return _LOCKED
    return {"dataReady": True, "metres": rows[0]["benchmark_distance_metres"],
            "previousMetres": rows[1]["benchmark_distance_metres"] if len(rows) > 1 else None}


def build_insights(database: Database, user_id: str, today: date) -> dict:
    """The Insights reply for `today` (her local date)."""
    monday = today - timedelta(days=today.weekday())
    return {
        "today": today.isoformat(),
        "consistency": _consistency(database, user_id, today, monday),
        "weeklyVolume": _weekly_volume(database, user_id, today, monday),
        "easyEffort": _easy_effort(database, user_id, today, monday),
        "recovery": _recovery(database, user_id, today),
        "benchmark": _benchmark(database, user_id, today),
        "shoe": _shoe(database, user_id),
        "strength": strength_insights(database, user_id, today),
    }
