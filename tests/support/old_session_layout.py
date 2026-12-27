"""A database at the layout before every session moved into one `workouts` table (runs in `workouts` with
`type IN ('run','walk','long')`, `done`, `watch_walk`; strength days in `strength_workouts`), filled with one row of
every old type, status and the walk mark, for the move's tests.

`apply_migrations_before(database, tmp_path, name)` applies every real migration numbered before `name`;
`seed_old_session_layout(database)` saves the rows with plain SQL in the old column names (the shared row builders
in `core_rows.py` write the current layout) and returns what each session must look like after the move."""

from backend import db
from tests.support.core_rows import CREATED_AT, adjustment_row, new_id, plan_row, user_row

MOVE_MIGRATION = "0038_move_sessions_into_one_workouts_table.sql"


def apply_migrations_before(database, tmp_path, name):
    """Apply every real migration numbered before `name`, as a database that hasn't had it yet."""
    before = tmp_path / "migrations"
    before.mkdir()
    for path in db.MIGRATIONS_DIR.glob("*.sql"):
        if path.name < name:
            (before / path.name).write_text(path.read_text(encoding="utf-8"), encoding="utf-8")
    db.apply_migrations(database, before)


_RUN_COLUMNS = ("id, user_id, plan_id, adjustment_id, scheduled_date, type, session_type, title, why_today, steps_json,"
                " planned_duration_s, planned_distance_km, status, skip_reason, coros_name, coros_activity_id,"
                " actual_started_at, actual_distance_km, actual_duration_s, actual_avg_hr, actual_splits_json,"
                " benchmark_distance_m, watch_walk, created_at")


def _old_run(workout_id, user_id, plan_id, day, type, session_type, status, adjustment_id=None, skip_reason=None,
             planned_duration_s=None, actual_distance_km=None, actual_duration_s=None, benchmark_distance_m=None,
             watch_walk=0, coros_activity_id=None, planned_distance_km=None, coros_name=None, actual_started_at=None,
             actual_avg_hr=None, actual_splits_json=None):
    values = (workout_id, user_id, plan_id, adjustment_id, day, type, session_type, "Some run", "Why this run.",
              '[{"kind": "run"}]', planned_duration_s, planned_distance_km, status, skip_reason, coros_name,
              coros_activity_id, actual_started_at, actual_distance_km, actual_duration_s, actual_avg_hr,
              actual_splits_json, benchmark_distance_m, watch_walk, CREATED_AT)
    return (f"INSERT INTO workouts ({_RUN_COLUMNS}) VALUES ({', '.join('?' for _ in values)})", values)


def old_strength_row(strength_id, user_id, plan_id, day, focus, status, plan_json, session_minutes,
                     title="Gym day title"):
    """A `strength_workouts` row in the old layout (from migration 0026 on, which added `session_minutes`)."""
    return ("INSERT INTO strength_workouts (id, user_id, plan_id, scheduled_date, focus, title, why_today, plan_json,"
            " status, created_at, session_minutes) VALUES (?, ?, ?, ?, ?, ?, 'Why this day.', ?, ?, ?, ?)",
            (strength_id, user_id, plan_id, day, focus, title, plan_json, status, CREATED_AT, session_minutes))


def seed_old_session_layout(database):
    """Save one user and plan with every old kind of session, a feedback row on a done run and a strength push.
    Returns (user_id, plan_id, expected, links): `expected` maps each session id to the columns it must have after
    the move (type, session_type, status, planned_duration_seconds, actual_duration_seconds,
    benchmark_distance_metres, steps_json); `links["feedback"]` / `links["push"]` is the session id the feedback row
    and the strength push must still point at."""
    user_id, plan_id, adjustment_id = new_id(), new_id(), new_id()
    ids = {name: new_id() for name in (
        "planned_run", "done_long", "skipped_walk_run", "missed_walk_run", "replaced_run", "done_one_off",
        "watch_walk", "done_benchmark", "planned_legs", "done_upper", "skipped_legs", "replaced_upper")}
    rows = [
        user_row(user_id), plan_row(plan_id, user_id), adjustment_row(adjustment_id, user_id, plan_id),
        _old_run(ids["planned_run"], user_id, plan_id, "2026-11-20", "run", "easy_run", "planned",
                 planned_duration_s=1800, planned_distance_km=5.0, coros_name="Cadence · Some run · 30 min"),
        _old_run(ids["done_long"], user_id, plan_id, "2026-11-21", "long", None, "done", planned_duration_s=3600,
                 actual_distance_km=6.5, actual_duration_s=3550, coros_activity_id="a-long",
                 coros_name="Cadence · Some run · 60 min", actual_started_at="2026-11-21T07:05:00+11:00",
                 actual_avg_hr=141, actual_splits_json='[{"km": 1, "seconds": 540}]'),
        _old_run(ids["skipped_walk_run"], user_id, plan_id, "2026-11-22", "walk", None, "skipped",
                 skip_reason="too-busy", planned_duration_s=1500),
        _old_run(ids["missed_walk_run"], user_id, plan_id, "2026-11-23", "walk", "walk_run", "missed",
                 planned_duration_s=1500),
        _old_run(ids["replaced_run"], user_id, plan_id, "2026-11-24", "run", "intervals", "replaced",
                 adjustment_id=adjustment_id, planned_duration_s=2400),
        _old_run(ids["done_one_off"], user_id, None, "2026-11-24", "run", None, "done",
                 actual_distance_km=3.0, actual_duration_s=1200, coros_activity_id="a-one-off"),
        _old_run(ids["watch_walk"], user_id, None, "2026-11-25", "walk", None, "done", watch_walk=1,
                 actual_distance_km=2.0, actual_duration_s=1500, coros_activity_id="a-walk"),
        _old_run(ids["done_benchmark"], user_id, plan_id, "2026-11-26", "run", "benchmark", "done",
                 planned_duration_s=1500, actual_distance_km=2.5, actual_duration_s=1510, benchmark_distance_m=910,
                 coros_activity_id="a-benchmark"),
        # A strength day on the planned run's date: the old tables kept them apart, the new index allows both.
        old_strength_row(ids["planned_legs"], user_id, plan_id, "2026-11-20", "legs", "planned", '{"legs": 1}', 20),
        old_strength_row(ids["done_upper"], user_id, plan_id, "2026-11-27", "upper_core", "done", '{"upper": 1}', 45),
        old_strength_row(ids["skipped_legs"], user_id, plan_id, "2026-11-28", "legs", "skipped", None, 30),
        old_strength_row(ids["replaced_upper"], user_id, plan_id, "2026-11-28", "upper_core", "replaced", None, 30),
        ("INSERT INTO feedback (id, user_id, workout_id, felt, note, created_at, hurts_at)"
         " VALUES (?, ?, ?, 'hard', 'Calves tight', ?, ?)", (new_id(), user_id, ids["done_long"], CREATED_AT, CREATED_AT)),
        ("INSERT INTO strength_pushes (id, user_id, strength_workout_id, scheduled_date, name, plan_hash, version,"
         " status, created_at) VALUES (?, ?, ?, '2026-11-27', 'Cadence · 2026-11-27 · Upper-Core', 'hash', 1, 'sent',"
         " ?)", (new_id(), user_id, ids["done_upper"], CREATED_AT)),
        ("INSERT INTO strength_pushes (id, user_id, strength_workout_id, scheduled_date, name, plan_hash, version,"
         " status, created_at, error) VALUES (?, ?, ?, '2026-11-27', 'Cadence · 2026-11-27 · Upper-Core · v2',"
         " 'hash-2', 2, 'failed', ?, 'exit 2')", (new_id(), user_id, ids["done_upper"], CREATED_AT)),
    ]
    database.batch(rows)

    def run(type, session_type, status, planned=None, actual=None, benchmark=None):
        return {"type": type, "session_type": session_type, "status": status, "planned_duration_seconds": planned,
                "actual_duration_seconds": actual, "benchmark_distance_metres": benchmark,
                "steps_json": '[{"kind": "run"}]'}

    def strength(focus, status, plan_json, minutes):
        return {"type": "strength", "session_type": focus, "status": status, "planned_duration_seconds": minutes * 60,
                "actual_duration_seconds": None, "benchmark_distance_metres": None, "steps_json": plan_json}

    expected = {
        ids["planned_run"]: run("run", "easy_run", "planned", planned=1800),
        ids["done_long"]: run("run", "long_easy_run", "completed", planned=3600, actual=3550),
        ids["skipped_walk_run"]: run("run", "walk_run", "skipped", planned=1500),
        ids["missed_walk_run"]: run("run", "walk_run", "missed", planned=1500),
        ids["replaced_run"]: run("run", "intervals", "replaced", planned=2400),
        ids["done_one_off"]: run("run", None, "completed", actual=1200),
        ids["watch_walk"]: run("walk", None, "completed", actual=1500),
        ids["done_benchmark"]: run("run", "benchmark", "completed", planned=1500, actual=1510, benchmark=910),
        ids["planned_legs"]: strength("legs", "planned", '{"legs": 1}', 20),
        ids["done_upper"]: strength("upper_core", "completed", '{"upper": 1}', 45),
        ids["skipped_legs"]: strength("legs", "skipped", None, 30),
        ids["replaced_upper"]: strength("upper_core", "replaced", None, 30),
    }
    links = {"feedback": ids["done_long"], "push": ids["done_upper"]}
    return user_id, plan_id, expected, links
