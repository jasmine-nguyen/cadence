"""The Insights screen's reply (GET /insights), read-only from saved runs.

Weeks run Monday to Sunday around `today` (her local date). Each metric carries `dataReady`; a locked one is
`{"dataReady": False}` and the app shows it as a locked card. Distances stay km: the app writes them in her units.
Health data: values go into the reply only, never into logs or errors.
"""

from datetime import date, timedelta

from backend.db import Database
from backend.planned_workouts import read_current_plan, read_done_runs, read_plan_workouts

_LOCKED = {"dataReady": False}


def _streak(rows: list[dict]) -> int:
    """Plan runs done in a row, newest first: skipped and still-planned runs are passed over, a missed run ends it."""
    streak = 0
    for row in reversed(rows):
        if row["status"] == "missed":
            break
        if row["status"] == "done":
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
        "done": sum(row["status"] == "done" for row in counted),
        "total": len(counted),
        "streak": _streak(to_today),
        # 1 means her first plan run is done: the app shows "first session logged".
        "doneInPlan": sum(row["status"] == "done" for row in to_today),
    }


def _weekly_volume(database: Database, user_id: str, today: date, monday: date) -> dict:
    earlier = database.execute(
        "SELECT 1 FROM workouts WHERE user_id = ? AND status = 'done' AND scheduled_date < ? LIMIT 1",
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


def build_insights(database: Database, user_id: str, today: date) -> dict:
    """The Insights reply for `today` (her local date)."""
    monday = today - timedelta(days=today.weekday())
    return {
        "today": today.isoformat(),
        "consistency": _consistency(database, user_id, today, monday),
        "weeklyVolume": _weekly_volume(database, user_id, today, monday),
        "easyEffort": _LOCKED,
        "recovery": _LOCKED,
        "benchmark": _LOCKED,  # CAD-73 saves the benchmark result
    }
