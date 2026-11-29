"""Shared row builders for the core tables: each returns an (sql, params) pair for `execute` / `batch`."""

import uuid

CREATED_AT = "2026-11-19T10:00:00+00:00"
DAY = "2026-11-20"


def new_id():
    return str(uuid.uuid4())


def user_row(user_id):
    return (
        "INSERT INTO users (id, email, created_at) VALUES (?, ?, ?)",
        (user_id, f"{user_id}@example.test", CREATED_AT),
    )


def plan_row(plan_id, user_id, status="active", days_per_week=4, start_date="2026-11-16"):
    return (
        "INSERT INTO plans (id, user_id, goal_type, days_per_week, status, start_date, weeks_total, created_at)"
        " VALUES (?, ?, '5k', ?, ?, ?, 8, ?)",
        (plan_id, user_id, days_per_week, status, start_date, CREATED_AT),
    )


def workout_row(
    user_id,
    plan_id,
    day=DAY,
    status="planned",
    adjustment_id=None,
    coros_activity_id=None,
    workout_id=None,
    title="Easy run",
    steps_json=None,
    planned_duration_s=None,
    coros_name=None,
    type="run",
    **actuals,
):
    """A workouts row. `actuals` (e.g. actual_duration_s, actual_started_at) are only written when given."""
    columns = {
        "id": workout_id or new_id(),
        "user_id": user_id,
        "plan_id": plan_id,
        "adjustment_id": adjustment_id,
        "scheduled_date": day,
        "type": type,
        "title": title,
        "steps_json": steps_json,
        "planned_duration_s": planned_duration_s,
        "coros_name": coros_name,
        "status": status,
        "coros_activity_id": coros_activity_id,
        "created_at": CREATED_AT,
        **actuals,
    }
    return (
        f"INSERT INTO workouts ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
        tuple(columns.values()),
    )


def feedback_row(user_id, workout_id, felt):
    return (
        "INSERT INTO feedback (id, user_id, workout_id, felt, created_at) VALUES (?, ?, ?, ?, ?)",
        (new_id(), user_id, workout_id, felt, CREATED_AT),
    )


def adjustment_row(adjustment_id, user_id, plan_id):
    return (
        "INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
        " VALUES (?, ?, ?, 'app_edit', 'reschedule', 'Moved to rest after a short night.', 0, ?)",
        (adjustment_id, user_id, plan_id, CREATED_AT),
    )
