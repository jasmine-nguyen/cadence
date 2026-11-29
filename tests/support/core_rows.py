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


def plan_row(
    plan_id, user_id, status="active", days_per_week=4, start_date="2026-11-16", weeks_total=8, paused_on=None
):
    # paused_on only when set: some tests insert before migration 0003 adds it.
    extra_column, extra_value = (", paused_on", ", ?") if paused_on else ("", "")
    return (
        f"INSERT INTO plans (id, user_id, goal_type, days_per_week, status, start_date, weeks_total{extra_column},"
        f" created_at) VALUES (?, ?, '5k', ?, ?, ?, ?{extra_value}, ?)",
        (plan_id, user_id, days_per_week, status, start_date, weeks_total, *([paused_on] if paused_on else []), CREATED_AT),
    )


def plan_week_row(plan_id, week, title=None, phase=None, deload=0, focus=None):
    return (
        "INSERT INTO plan_weeks (plan_id, week, title, phase, deload, focus) VALUES (?, ?, ?, ?, ?, ?)",
        (plan_id, week, title, phase, deload, focus),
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
    why_today=None,
    session_type=None,
    workout_type="run",
    actual_duration_s=None,
    actual_distance_km=None,
):
    # The type stays an SQL literal: tests swap it ('run' -> 'swim') to check the allowed list.
    return (
        "INSERT INTO workouts (id, user_id, plan_id, adjustment_id, scheduled_date, type, title, steps_json,"
        " planned_duration_s, coros_name, why_today, session_type, actual_duration_s, actual_distance_km,"
        " status, coros_activity_id, created_at)"
        f" VALUES (?, ?, ?, ?, ?, '{workout_type}', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            workout_id or new_id(),
            user_id,
            plan_id,
            adjustment_id,
            day,
            title,
            steps_json,
            planned_duration_s,
            coros_name,
            why_today,
            session_type,
            actual_duration_s,
            actual_distance_km,
            status,
            coros_activity_id,
            CREATED_AT,
        ),
    )


def adjustment_row(adjustment_id, user_id, plan_id):
    return (
        "INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
        " VALUES (?, ?, ?, 'app_edit', 'reschedule', 'Moved to rest after a short night.', 0, ?)",
        (adjustment_id, user_id, plan_id, CREATED_AT),
    )
