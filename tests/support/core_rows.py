"""Shared row builders for the core tables (each returns an (sql, params) pair for `execute` / `batch`),
plus small readers for what tests check after a pause or resume."""

import uuid

from backend import db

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


def seed_user_plan(database, *workouts, **plan_kwargs):
    """Migrate, add one user with a plan (`plan_row` kwargs) and insert `workout_row` kwargs for each workout.

    A workout's `plan_id=None` makes it a one-off. Returns (user_id, plan_id).
    """
    db.apply_migrations(database)
    user_id, plan_id = new_id(), new_id()
    database.batch([
        user_row(user_id),
        plan_row(plan_id, user_id, **plan_kwargs),
        *[workout_row(user_id, w.pop("plan_id", plan_id), **w) for w in workouts],
    ])
    return user_id, plan_id


def feedback_row(user_id, workout_id, felt, note=None):
    return (
        "INSERT INTO feedback (id, user_id, workout_id, felt, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (new_id(), user_id, workout_id, felt, note, CREATED_AT),
    )


def pause_state(database, plan_id):
    """The plan's (status, paused_on, paused_until)."""
    [row] = database.execute("SELECT status, paused_on, paused_until FROM plans WHERE id = ?", (plan_id,))
    return row["status"], row["paused_on"], row["paused_until"]


def planned_dates(database, plan_id):
    """The plan's planned run dates, earliest first."""
    rows = database.execute(
        "SELECT scheduled_date FROM workouts WHERE plan_id = ? AND status = 'planned' ORDER BY scheduled_date", (plan_id,)
    )
    return [row["scheduled_date"] for row in rows]


def adjustment_row(adjustment_id, user_id, plan_id):
    return (
        "INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
        " VALUES (?, ?, ?, 'app_edit', 'reschedule', 'Moved to rest after a short night.', 0, ?)",
        (adjustment_id, user_id, plan_id, CREATED_AT),
    )
