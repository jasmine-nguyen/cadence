"""The core tables migration (users, plans, life_events, adjustments, workouts, feedback) on both
back ends: it applies once, and the schema's rules and foreign keys are enforced through `execute`/`batch`."""

import sqlite3
import uuid

import pytest

from backend import db

CORE_TABLES = {"users", "plans", "life_events", "adjustments", "workouts", "feedback"}
CREATED_AT = "2026-11-19T10:00:00+00:00"
DAY = "2026-11-20"


def _new_id():
    return str(uuid.uuid4())


def _user(user_id):
    return (
        "INSERT INTO users (id, email, created_at) VALUES (?, ?, ?)",
        (user_id, f"{user_id}@example.test", CREATED_AT),
    )


def _plan(plan_id, user_id, status="active"):
    return (
        "INSERT INTO plans (id, user_id, goal_type, days_per_week, status, start_date, weeks_total, created_at)"
        " VALUES (?, ?, '5k', 4, ?, '2026-11-16', 8, ?)",
        (plan_id, user_id, status, CREATED_AT),
    )


def _workout(user_id, plan_id, day=DAY, status="planned", adjustment_id=None, coros_activity_id=None, workout_id=None):
    return (
        "INSERT INTO workouts (id, user_id, plan_id, adjustment_id, scheduled_date, type, title, status,"
        " coros_activity_id, created_at) VALUES (?, ?, ?, ?, ?, 'run', 'Easy run', ?, ?, ?)",
        (workout_id or _new_id(), user_id, plan_id, adjustment_id, day, status, coros_activity_id, CREATED_AT),
    )


def _adjustment(adjustment_id, user_id, plan_id):
    return (
        "INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
        " VALUES (?, ?, ?, 'app_edit', 'reschedule', 'Moved to rest after a short night.', 0, ?)",
        (adjustment_id, user_id, plan_id, CREATED_AT),
    )


def _feedback(user_id, workout_id, felt):
    return (
        "INSERT INTO feedback (id, user_id, workout_id, felt, created_at) VALUES (?, ?, ?, ?, ?)",
        (_new_id(), user_id, workout_id, felt, CREATED_AT),
    )


def _count(database, table):
    return database.execute(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]


def test_core_tables_apply_once_and_refuse_broken_links_duplicate_live_workouts_and_bad_feedback(backend_db):
    database, backend_name, _, _ = backend_db

    # The real migrations folder builds the six core tables, once.
    assert db.apply_migrations(database) == ["0001_create_core_tables.sql"]
    assert db.apply_migrations(database) == []
    tables = {row["name"] for row in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert CORE_TABLES <= tables

    user_id, plan_id = _new_id(), _new_id()
    first_id, done_id = _new_id(), _new_id()
    database.batch([
        _user(user_id),
        _plan(plan_id, user_id),
        _workout(user_id, plan_id, workout_id=first_id),
        # A done run on another day, carrying its COROS activity id.
        _workout(user_id, plan_id, day="2026-11-18", status="done", coros_activity_id="coros-act-1", workout_id=done_id),
        # Ad-hoc runs (no plan) on the same day as a planned one are exempt from one-per-day,
        # and many workouts may have no COROS activity yet.
        _workout(user_id, None),
        _workout(user_id, None),
    ])
    # Feedback takes the app's three values.
    for felt in ("easy", "just_right", "hard"):
        workout_id = _new_id()
        database.batch([_workout(user_id, None, day="2026-11-17", workout_id=workout_id), _feedback(user_id, workout_id, felt)])
    database.batch([_feedback(user_id, done_id, "hard")])

    missing = _new_id()
    refused = {
        "second live planned workout on the same day": ("workouts", _workout(user_id, plan_id)),
        "workout for a missing user": ("workouts", _workout(missing, None, day="2026-11-25")),
        "workout on a missing plan": ("workouts", _workout(user_id, missing, day="2026-11-25")),
        "feedback on a missing workout": ("feedback", _feedback(user_id, missing, "easy")),
        "feedback outside easy/just_right/hard": ("feedback", _feedback(user_id, first_id, "great")),
        "second feedback for one workout": ("feedback", _feedback(user_id, done_id, "easy")),
        "same COROS activity on two workouts": ("workouts", _workout(user_id, None, coros_activity_id="coros-act-1")),
        "second active plan": ("plans", _plan(_new_id(), user_id)),
    }
    for case, (table, statement) in refused.items():
        before = _count(database, table)
        with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
            database.batch([statement])
            pytest.fail(f"{backend_name}: {case} was accepted")
        assert _count(database, table) == before, f"{backend_name}: {case} left a row behind"

    # Plans change by replacing, never editing: the old row becomes `replaced`, the new one
    # carries the adjustment that made it, and the day still has exactly one live workout.
    adjustment_id = _new_id()
    database.batch([
        ("UPDATE workouts SET status = 'replaced' WHERE id = ?", (first_id,)),
        _adjustment(adjustment_id, user_id, plan_id),
        _workout(user_id, plan_id, adjustment_id=adjustment_id),
    ])
    live = database.execute(
        "SELECT adjustment_id FROM workouts WHERE plan_id = ? AND scheduled_date = ? AND status = 'planned'",
        (plan_id, DAY),
    )
    assert live == [{"adjustment_id": adjustment_id}]
