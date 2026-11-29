"""The Today screen's reply: today's run with its WHY TODAY, this week's strip and totals, or 'empty'.

Read-only, and imports only the database and planned-workout helpers so the app server's cold
start stays free of COROS and Claude.
"""

from datetime import date, timedelta

from backend.db import Database
from backend.planned_workouts import plan_week_number, planned_minutes, read_plan_week_workouts

_TODAY_PREFERENCE = ("done", "planned", "missed")


def _minutes(value: float | None) -> int | None:
    return round(value) if value is not None else None


def _dot(rows: list[dict], day: date, today: date) -> str | None:
    statuses = {row["status"] for row in rows}
    if "done" in statuses:
        return "done"
    if day == today:
        return "today"
    if day > today and "planned" in statuses:
        return "scheduled"
    return None


def _workout(rows: list[dict]) -> dict | None:
    """Today's run: a done one first, then planned, then missed; None on a rest day."""
    for status in _TODAY_PREFERENCE:
        for row in rows:
            if row["status"] == status:
                return {
                    "id": row["id"],
                    "title": row["title"],
                    "sessionType": row["session_type"],
                    "date": row["scheduled_date"],
                    "minutes": _minutes(planned_minutes(row)),
                    "why": row["why_today"] or row["adjustment_reason"],
                    "status": row["status"],
                }
    return None


def build_today(database: Database, user_id: str, today: date) -> dict:
    """The Today reply for `today` (her local date). `{"state": "empty"}` without an active or paused plan."""
    plans = database.execute(
        "SELECT id, start_date, weeks_total FROM plans WHERE user_id = ? AND status IN ('active', 'paused')",
        (user_id,),
    )
    if not plans:  # at most one: the one_active_plan index
        return {"state": "empty"}
    plan = plans[0]

    # The Monday-to-Sunday week holding today: plans start on a Monday, so it's the plan week while the plan runs.
    first_day = today - timedelta(days=today.weekday())
    days = [first_day + timedelta(days=offset) for offset in range(7)]
    rows = read_plan_week_workouts(database, user_id, plan["id"], days[0].isoformat(), days[-1].isoformat())
    by_day = {day: [row for row in rows if row["scheduled_date"] == day.isoformat()] for day in days}

    done = [row for row in rows if row["status"] == "done"]
    return {
        "state": "planned",
        "week": {
            "number": plan_week_number(plan["start_date"], plan["weeks_total"], today),
            "total": plan["weeks_total"],
            "workoutsDone": len(done),
            "workoutsTotal": len(rows),
            "minutesDone": _minutes(sum((row["actual_duration_s"] or 0) for row in done) / 60),
            "minutesPlanned": _minutes(sum(planned_minutes(row) or 0 for row in rows)),
        },
        "strip": [
            {"date": day.isoformat(), "isToday": day == today, "dot": _dot(by_day[day], day, today)} for day in days
        ],
        "workout": _workout(by_day[today]),
    }
