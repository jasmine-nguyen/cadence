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


def _migrated_user_and_plan(database):
    db.apply_migrations(database)
    user_id, plan_id = _new_id(), _new_id()
    database.batch([_user(user_id), _plan(plan_id, user_id)])
    return user_id, plan_id


def _life_event(user_id, kind="sick"):
    return (
        "INSERT INTO life_events (id, user_id, kind, start_date, created_at) VALUES (?, ?, ?, '2026-11-19', ?)",
        (_new_id(), user_id, kind, CREATED_AT),
    )


def test_single_execute_calls_also_refuse_missing_references(backend_db):
    # [A1] Foreign keys hold on a lone `execute`, not just inside `batch`.
    database, backend_name, _, _ = backend_db
    user_id, plan_id = _migrated_user_and_plan(database)
    missing = _new_id()
    for case, (sql, params) in {
        "workout for a missing user": _workout(missing, None),
        "workout on a missing adjustment": _workout(user_id, plan_id, adjustment_id=missing),
        "feedback on a missing workout": _feedback(user_id, missing, "easy"),
        "adjustment on a missing plan": _adjustment(_new_id(), user_id, missing),
    }.items():
        with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
            database.execute(sql, params)
            pytest.fail(f"{backend_name}: {case} was accepted")
    assert _count(database, "workouts") == 0 and _count(database, "feedback") == 0


def test_a_batch_with_one_broken_link_saves_none_of_its_rows(backend_db):
    # [A2] A user plus a workout on a missing plan, in one batch: the user isn't saved either.
    database, _, _, _ = backend_db
    db.apply_migrations(database)
    user_id = _new_id()
    with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
        database.batch([_user(user_id), _workout(user_id, _new_id())])
    assert _count(database, "users") == 0
    assert _count(database, "workouts") == 0


def test_adjustments_refuse_a_missing_life_event_and_accept_a_real_one(backend_db):
    # [A3]
    database, _, _, _ = backend_db
    user_id, plan_id = _migrated_user_and_plan(database)
    sql, params = _adjustment(_new_id(), user_id, plan_id)
    linked_sql = sql.replace("(id, user_id,", "(life_event_id, id, user_id,").replace("VALUES (?,", "VALUES (?, ?,")
    with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
        database.batch([(linked_sql, (_new_id(), *params))])
    event_sql, event_params = _life_event(user_id)
    database.batch([(event_sql, event_params), (linked_sql, (event_params[0], *_adjustment(_new_id(), user_id, plan_id)[1]))])
    assert _count(database, "adjustments") == 1


@pytest.mark.parametrize(
    "first_status, second_status, accepted",
    [
        ("done", "planned", False),  # a done run is still the day's live workout
        ("planned", "done", False),
        ("skipped", "planned", True),  # skipped, missed and replaced days can be planned again
        ("missed", "planned", True),
        ("replaced", "planned", True),
        ("planned", "skipped", True),
    ],
)
def test_only_planned_or_done_count_as_the_days_live_workout(backend_db, first_status, second_status, accepted):
    # [A4]
    database, backend_name, _, _ = backend_db
    user_id, plan_id = _migrated_user_and_plan(database)
    database.batch([_workout(user_id, plan_id, status=first_status)])
    second = _workout(user_id, plan_id, status=second_status)
    if accepted:
        database.batch([second])
        assert _count(database, "workouts") == 2
    else:
        with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
            database.batch([second])
        assert _count(database, "workouts") == 1, backend_name


def test_two_users_can_each_have_an_active_plan_and_a_workout_on_the_same_day(backend_db):
    # [A5] Both unique indexes are per user.
    database, _, _, _ = backend_db
    first_user, first_plan = _migrated_user_and_plan(database)
    second_user, second_plan = _new_id(), _new_id()
    database.batch([
        _user(second_user),
        _plan(second_plan, second_user),
        _workout(first_user, first_plan),
        _workout(second_user, second_plan),
    ])
    assert _count(database, "plans") == 2 and _count(database, "workouts") == 2


@pytest.mark.parametrize(
    "existing_status, new_status, accepted",
    [
        ("paused", "active", False),  # a paused plan still blocks a second live plan
        ("active", "paused", False),
        ("finished", "active", True),
        ("replaced", "active", True),
    ],
)
def test_a_paused_plan_blocks_a_new_one_but_a_finished_or_replaced_plan_does_not(
    backend_db, existing_status, new_status, accepted
):
    # [A6]
    database, _, _, _ = backend_db
    db.apply_migrations(database)
    user_id = _new_id()
    database.batch([_user(user_id), _plan(_new_id(), user_id, status=existing_status)])
    second = _plan(_new_id(), user_id, status=new_status)
    if accepted:
        database.batch([second])
        assert _count(database, "plans") == 2
    else:
        with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
            database.batch([second])
        assert _count(database, "plans") == 1


def test_values_outside_the_allowed_lists_are_refused(backend_db):
    # [A7] Each CHECK refuses a value the app never sends; the edges of days_per_week are kept.
    database, backend_name, _, _ = backend_db
    user_id, plan_id = _migrated_user_and_plan(database)

    def finished(days):  # a finished plan, so the one-active-plan rule doesn't interfere
        sql, _ = _plan(None, None)
        return sql.replace("'5k', 4,", "'5k', ?,"), (_new_id(), user_id, days, "finished", CREATED_AT)

    database.batch([finished(1), finished(7)])

    workout_sql, workout_params = _workout(user_id, None)
    adj_sql, adj_params = _adjustment(_new_id(), user_id, plan_id)
    refused = {
        "days_per_week 0": finished(0),
        "days_per_week 8": finished(8),
        "goal_type marathon": (_plan(_new_id(), user_id)[0].replace("'5k'", "'marathon'"), _plan(_new_id(), user_id, "finished")[1]),
        "plan status archived": _plan(_new_id(), user_id, status="archived"),
        "workout type swim": (workout_sql.replace("'run'", "'swim'"), workout_params),
        "workout status cancelled": _workout(user_id, None, status="cancelled"),
        "skip_reason lazy": (
            workout_sql.replace("coros_activity_id,", "coros_activity_id, skip_reason,").replace("?, ?)", "?, ?, 'lazy')"),
            workout_params,
        ),
        "life event kind cold": _life_event(user_id, kind="cold"),
        "adjustment source manual": (adj_sql.replace("'app_edit'", "'manual'"), adj_params),
        "adjustment kind holiday": (adj_sql.replace("'reschedule'", "'holiday'"), adj_params),
        "used_ai 2": (adj_sql.replace(" 0, ?)", " 2, ?)"), adj_params),
        "units m": (
            "INSERT INTO users (id, email, units, created_at) VALUES (?, ?, 'm', ?)",
            (_new_id(), "units@example.test", CREATED_AT),
        ),
        "sex other": (
            "INSERT INTO users (id, email, sex, created_at) VALUES (?, ?, 'other', ?)",
            (_new_id(), "sex@example.test", CREATED_AT),
        ),
        "duplicate email": _user(user_id)[0:1] + ((_new_id(), f"{user_id}@example.test", CREATED_AT),),
    }
    for case, statement in refused.items():
        with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
            database.batch([statement])
            pytest.fail(f"{backend_name}: {case} was accepted")
    assert _count(database, "plans") == 3


def test_turso_refusing_the_foreign_keys_pragma_raises_instead_of_writing_unchecked(fake_turso, monkeypatch):
    # [A8] If Turso rejects the pragma, nothing is written with foreign keys silently off.
    from tests.support.database import TOKEN

    url, server = fake_turso(TOKEN)
    database = db.connect({"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": TOKEN})
    db.apply_migrations(database)
    real_run_stmt = server._run_stmt

    def refuse_pragma(stmt):
        if stmt["sql"].upper().startswith("PRAGMA FOREIGN_KEYS"):
            return None, {"message": "pragma not allowed", "code": "SQLITE_AUTH"}
        return real_run_stmt(stmt)

    monkeypatch.setattr(server, "_run_stmt", refuse_pragma)
    with pytest.raises(db.TursoError):
        database.execute(*_workout(_new_id(), None))
