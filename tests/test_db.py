"""The database module: one code path to Turso (over HTTPS) or a local SQLite file,
numbered SQL migrations applied in order, once each, all-or-nothing per file, and the core
tables migration's rules and foreign keys. Turso errors never carry the URL or token."""

import socket
import sqlite3

import pytest

from backend import db
from tests.support.core_rows import CREATED_AT, DAY
from tests.support.core_rows import adjustment_row as _adjustment
from tests.support.core_rows import feedback_row as _feedback
from tests.support.core_rows import new_id as _new_id
from tests.support.core_rows import plan_row as _plan
from tests.support.core_rows import seed_user_with_plan
from tests.support.core_rows import user_row as _user
from tests.support.core_rows import workout_row as _workout
from tests.support.database import TOKEN
from tests.support.old_session_layout import MOVE_MIGRATION, old_strength_row, seed_old_session_layout
from tests.support.old_session_layout import apply_migrations_before as _apply_migrations_before

MIGRATION_0001 = """
-- the first table
CREATE TABLE runs (id INTEGER PRIMARY KEY, day TEXT NOT NULL, km REAL, raw BLOB);
"""

MIGRATION_0002 = """
ALTER TABLE runs ADD COLUMN note TEXT;
INSERT INTO runs (day, km, note) VALUES ('2026-11-13', 8.0, 'easy; then strides');
"""

MIGRATION_0003_BROKEN = """
CREATE TABLE extra (id INTEGER PRIMARY KEY);
INSERT INTO table_that_does_not_exist VALUES (1);
"""


def _applied_names(database):
    return [row["name"] for row in database.execute("SELECT name FROM schema_migrations ORDER BY name")]


def test_numbered_migrations_apply_in_order_once_each_and_all_or_nothing_on_both_backends(both_backends_db, tmp_path):
    database, backend_name, server, local_file = both_backends_db
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    # Written out of order on purpose: the number decides the order, not the file system.
    (migrations / "0002_add_run_note.sql").write_text(MIGRATION_0002, encoding="utf-8")
    (migrations / "0001_create_runs.sql").write_text(MIGRATION_0001, encoding="utf-8")

    # The secrets decide the back end: Turso talks to the server and leaves no local file.
    assert db.apply_migrations(database, migrations) == ["0001_create_runs.sql", "0002_add_run_note.sql"]
    if backend_name == "turso":
        assert server.requests, "Turso back end should talk to the server"
        assert not local_file.exists()
    else:
        assert local_file.exists()

    # A second run applies nothing.
    assert db.apply_migrations(database, migrations) == []
    assert _applied_names(database) == ["0001_create_runs.sql", "0002_add_run_note.sql"]

    # Rows come back as dicts with typed values, the same on both back ends.
    database.execute(
        "INSERT INTO runs (day, km, raw, note) VALUES (?, ?, ?, ?)",
        ("2026-11-14", 5.5, b"\x00\x01\xfe\xff", None),
    )
    assert database.execute("SELECT id, day, km, raw, note FROM runs ORDER BY id") == [
        {"id": 1, "day": "2026-11-13", "km": 8.0, "raw": None, "note": "easy; then strides"},
        {"id": 2, "day": "2026-11-14", "km": 5.5, "raw": b"\x00\x01\xfe\xff", "note": None},
    ]

    # A migration that fails part-way leaves nothing behind and isn't recorded.
    (migrations / "0003_broken.sql").write_text(MIGRATION_0003_BROKEN, encoding="utf-8")
    with pytest.raises((db.TursoError, sqlite3.Error)):
        db.apply_migrations(database, migrations)
    assert database.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'extra'") == []
    assert _applied_names(database) == ["0001_create_runs.sql", "0002_add_run_note.sql"]


@pytest.fixture(autouse=True)
def _no_turso_keys_in_the_environment(monkeypatch):
    # `main()` fills empty Turso keys from the environment: a developer's exported URL
    # must never send these tests to the live database.
    monkeypatch.delenv("TURSO_DATABASE_URL", raising=False)
    monkeypatch.delenv("TURSO_AUTH_TOKEN", raising=False)


def _local_file_in(monkeypatch, tmp_path):
    """Point `main()`'s local fallback at a file under `tmp_path` and return its path."""
    local_file = tmp_path / "data" / "cadence.db"
    real_connect = db.connect
    monkeypatch.setattr(db, "connect", lambda secrets, local_path=local_file: real_connect(secrets, local_path))
    return local_file


def _run_cli(monkeypatch, capsys, secrets, argv=None):
    def fake_get_secrets(*args, **kwargs):
        return dict(secrets)

    monkeypatch.setattr("backend.secrets.get_secrets", fake_get_secrets)
    monkeypatch.setattr(db, "get_secrets", fake_get_secrets, raising=False)
    code = 0
    try:
        db.main([] if argv is None else argv)  # never pytest's own arguments
    except SystemExit as exc:
        code = exc.code or 0
    out = capsys.readouterr()
    return code, out.out, out.err


def test_cli_reports_backend_and_migrations_and_refuses_insecure_url_without_leaking_secrets(
    monkeypatch, capsys, fake_turso
):
    url, server = fake_turso(TOKEN)

    # The Mac connection check against Turso: the first run applies the core tables, the next is up to date.
    code, out, err = _run_cli(monkeypatch, capsys, {"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": TOKEN})
    assert code == 0, err
    assert out.splitlines() == [
        "database: turso",
        "applied: 0001_create_core_tables.sql, 0002_add_strength_days_to_plans.sql, 0003_add_paused_on_to_plans.sql,"
        " 0004_add_plan_reasons.sql, 0005_add_activity_details_to_workouts.sql, 0006_create_plan_weeks.sql,"
        " 0007_create_plan_generation_runs.sql, 0008_add_coros_synced_at_to_users.sql, 0009_create_check_ins.sql,"
        " 0010_create_calendar_sync_locks.sql, 0011_add_coach_asked_at_to_adjustments.sql,"
        " 0012_add_push_reminders_to_users.sql, 0013_add_reminder_on_to_users.sql,"
        " 0014_create_daily_signals.sql, 0015_create_period_starts.sql, 0016_create_shoes.sql,"
        " 0017_create_exercise_catalog.sql, 0018_add_benchmark_distance_to_workouts.sql,"
        " 0019_create_strength_workouts.sql, 0020_create_strength_pushes.sql, 0021_create_account_logins.sql,"
        " 0022_add_claimed_at_to_check_ins.sql, 0023_add_heart_rate_to_users.sql, 0024_create_push_tokens.sql,"
        " 0025_add_progression_to_plans.sql,"
        " 0026_add_strength_session_minutes.sql, 0028_create_pace_changes.sql,"
        " 0029_create_ease_offer_dismissals.sql, 0030_create_watch_entries.sql, 0031_add_plan_first_day.sql,"
        " 0032_create_strength_push_history.sql, 0033_create_coach_usage.sql, 0034_remove_slashes_from_saved_titles.sql,"
        " 0035_add_pain_report_to_feedback.sql, 0036_add_strength_goal_to_plans.sql,"
        " 0037_add_watch_walk_to_workouts.sql, 0038_move_sessions_into_one_workouts_table.sql,"
        " 0039_add_source_to_period_starts.sql,"
        " 0040_add_effort_rating_to_workouts.sql",
    ]
    code, out, err = _run_cli(monkeypatch, capsys, {"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": TOKEN})
    assert code == 0, err
    assert out.splitlines() == ["database: turso", "up to date"]
    assert server.requests, "the CLI should have reached the Turso server"
    for text in (out, err):
        assert url not in text and "127.0.0.1" not in text
        assert TOKEN not in text

    # A non-https Turso URL is refused before any request: exit 1, fixed message, no URL or token.
    insecure = "http://evil.example/turso"
    code, out, err = _run_cli(monkeypatch, capsys, {"TURSO_DATABASE_URL": insecure, "TURSO_AUTH_TOKEN": TOKEN})
    assert code == 1
    assert "Turso URL must use https" in err
    for text in (out, err):
        assert "evil.example" not in text
        assert TOKEN not in text


def test_main_takes_turso_keys_from_the_environment_when_secrets_lack_them(
    monkeypatch, capsys, fake_turso, tmp_path
):
    # The release passes the Turso keys by environment, with no .env file on the runner.
    url, server = fake_turso(TOKEN)
    local_file = _local_file_in(monkeypatch, tmp_path)
    monkeypatch.setenv("TURSO_DATABASE_URL", url)
    monkeypatch.setenv("TURSO_AUTH_TOKEN", TOKEN)

    code, out, err = _run_cli(monkeypatch, capsys, {})

    assert code == 0, err
    assert out.splitlines()[0] == "database: turso"
    assert server.requests, "the migrations should have reached the Turso server"
    assert not local_file.exists(), "the release must never migrate a local file instead of Turso"


def test_main_require_turso_exits_1_without_touching_a_local_file_when_turso_is_unset(
    monkeypatch, capsys, tmp_path
):
    # In release mode a missing Turso URL must fail the step, not quietly migrate a throwaway SQLite file.
    local_file = _local_file_in(monkeypatch, tmp_path)

    code, out, err = _run_cli(monkeypatch, capsys, {}, argv=["--require-turso"])

    assert code == 1
    assert "Turso is not configured" in err
    assert "database: local" not in out
    assert not local_file.exists()


def test_main_require_turso_error_never_contains_the_token(monkeypatch, capsys, fake_turso, tmp_path):
    # The server refuses the token, so the release step fails; its output must not hold the token or URL.
    url, _ = fake_turso("a-different-token")
    _local_file_in(monkeypatch, tmp_path)
    monkeypatch.setenv("TURSO_DATABASE_URL", url)
    monkeypatch.setenv("TURSO_AUTH_TOKEN", TOKEN)

    code, out, err = _run_cli(monkeypatch, capsys, {}, argv=["--require-turso"])

    assert code == 1
    assert err.startswith("error: ")
    for text in (out, err):
        assert TOKEN not in text
        assert url not in text and "127.0.0.1" not in text


@pytest.mark.parametrize("argv, code", [(["--help"], 0), (["--requre-turso"], 2)], ids=["help", "typo"])
def test_main_help_or_an_unknown_flag_exits_before_reading_secrets_or_connecting(monkeypatch, capsys, argv, code):
    # In the main checkout .env is prod: `--help` or a typo must never run the migrations.
    def must_not_run(*args, **kwargs):
        raise AssertionError("reached the database")

    monkeypatch.setattr(db, "get_secrets", must_not_run)
    monkeypatch.setattr(db, "connect", must_not_run)

    with pytest.raises(SystemExit) as exited:
        db.main(argv)

    assert exited.value.code == code
    out = capsys.readouterr()
    assert ("--require-turso" in out.out) if code == 0 else ("unrecognized arguments" in out.err)


@pytest.mark.parametrize(
    "secrets, env_url",
    [
        ({"TURSO_DATABASE_URL": "   ", "TURSO_AUTH_TOKEN": TOKEN}, None),  # blank in .env
        ({}, "   "),  # blank from the release's environment
    ],
)
def test_main_require_turso_refuses_a_blank_turso_url_like_a_missing_one(
    monkeypatch, capsys, tmp_path, secrets, env_url
):
    # [A5] A whitespace-only URL would make connect() fall back to the local file: release mode must refuse it.
    local_file = _local_file_in(monkeypatch, tmp_path)
    if env_url is not None:
        monkeypatch.setenv("TURSO_DATABASE_URL", env_url)

    code, out, err = _run_cli(monkeypatch, capsys, secrets, argv=["--require-turso"])

    assert code == 1
    assert "Turso is not configured" in err
    assert out == ""
    assert not local_file.exists()


def test_split_statements_keeps_trigger_bodies_whole_and_drops_comment_only_parts():
    script = (
        "CREATE TABLE a (x TEXT);\n"
        "CREATE TRIGGER t AFTER INSERT ON a BEGIN\n"
        "  UPDATE a SET x = 'one; two' WHERE x = NEW.x;\n"
        "END;\n"
        "-- just a comment\n"
    )
    assert db.split_statements(script) == [
        "CREATE TABLE a (x TEXT);",
        "CREATE TRIGGER t AFTER INSERT ON a BEGIN\n  UPDATE a SET x = 'one; two' WHERE x = NEW.x;\nEND;",
    ]


def test_columns_with_the_same_name_come_back_the_same_on_both_backends(tmp_path, fake_turso):
    # [A2] A join of two tables that both have `id` must not give a different row per back end.
    url, _ = fake_turso(TOKEN)
    local = db.connect({}, local_path=tmp_path / "cadence.db")
    turso = db.connect({"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": TOKEN})
    sql = "SELECT 1 AS id, 2 AS id"
    assert local.execute(sql) == turso.execute(sql)


def test_a_new_connection_sees_migrations_applied_by_an_earlier_one(both_backends_db, tmp_path):
    # [A3] What a run applied survives to the next run (a new process connects afresh).
    database, backend_name, server, local_file = both_backends_db
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_create_runs.sql").write_text(MIGRATION_0001, encoding="utf-8")
    assert db.apply_migrations(database, migrations) == ["0001_create_runs.sql"]

    secrets = {"TURSO_DATABASE_URL": server.url if server else "", "TURSO_AUTH_TOKEN": TOKEN}
    again = db.connect(secrets, local_path=local_file)
    assert db.apply_migrations(again, migrations) == []
    assert again.execute("SELECT name FROM sqlite_master WHERE name = 'runs'") == [{"name": "runs"}]


def test_cli_in_local_mode_lists_applied_files_then_reports_failures_with_exit_1(monkeypatch, capsys, tmp_path):
    # [A4] `python -m backend.db` with no Turso URL: the local file, the applied names, then a broken file.
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    (migrations / "0001_create_runs.sql").write_text(MIGRATION_0001, encoding="utf-8")
    (migrations / "0002_add_run_note.sql").write_text(MIGRATION_0002, encoding="utf-8")
    monkeypatch.setattr(db.connect, "__defaults__", (tmp_path / "data" / "cadence.db",))
    monkeypatch.setattr(db.apply_migrations, "__defaults__", (migrations,))

    code, out, err = _run_cli(monkeypatch, capsys, {"TURSO_DATABASE_URL": ""})
    assert code == 0, err
    assert out.splitlines() == ["database: local", "applied: 0001_create_runs.sql, 0002_add_run_note.sql"]

    code, out, _ = _run_cli(monkeypatch, capsys, {"TURSO_DATABASE_URL": ""})
    assert out.splitlines() == ["database: local", "up to date"]

    (migrations / "0003_broken.sql").write_text(MIGRATION_0003_BROKEN, encoding="utf-8")
    code, out, err = _run_cli(monkeypatch, capsys, {"TURSO_DATABASE_URL": ""})
    assert code == 1
    assert err.startswith("error: ") and "Traceback" not in err


@pytest.mark.parametrize(
    "url",
    ["http://evil.example", "http://evil.example:8080/db", "ftp://cadence.turso.io", "cadence.turso.io", "https://"],
)
def test_non_https_turso_url_is_refused_without_echoing_it(url):
    with pytest.raises(db.TursoError) as caught:
        db.connect({"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": TOKEN})
    assert str(caught.value) == "Turso URL must use https"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("libsql://cadence-test.turso.io", "https://cadence-test.turso.io"),
        ("https://cadence-test.turso.io/", "https://cadence-test.turso.io"),
        ("http://127.0.0.1:8080", "http://127.0.0.1:8080"),
        ("http://localhost:8080/", "http://localhost:8080"),
    ],
)
def test_libsql_is_rewritten_to_https_and_plain_http_allowed_only_for_localhost(raw, expected):
    assert db._turso_base_url(raw) == expected


def test_missing_token_is_refused_before_any_request(fake_turso):
    url, server = fake_turso(TOKEN)
    with pytest.raises(db.TursoError, match="TURSO_AUTH_TOKEN is not set"):
        db.connect({"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": " "})
    assert server.requests == []


def _unused_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize(
    "case, sql, expected",
    [
        ("wrong_token", "SELECT 1", "Turso request failed: HTTP 401"),
        ("unreachable", "SELECT 1", "Turso unreachable"),
        ("sql_error", "SELECT * FROM no_such_table WHERE x = ?", "Turso SQL error"),
    ],
)
def test_turso_errors_never_contain_token_url_or_arguments(fake_turso, case, sql, expected):
    url, _ = fake_turso(TOKEN)
    if case == "wrong_token":
        database = db.TursoDatabase(url, "wrong-" + TOKEN)
    elif case == "unreachable":
        database = db.TursoDatabase(f"http://127.0.0.1:{_unused_port()}", TOKEN)
    else:
        database = db.TursoDatabase(url, TOKEN)
    params = (TOKEN,) if "?" in sql else ()
    with pytest.raises(db.TursoError) as caught:
        database.execute(sql, params)
    message = str(caught.value)
    assert message.startswith(expected)
    assert TOKEN not in message and "127.0.0.1" not in message
    assert caught.value.__cause__ is None


def test_turso_non_json_reply_raises_fixed_error(fake_turso):
    url, server = fake_turso(TOKEN)
    server.reply_html = True
    with pytest.raises(db.TursoError) as caught:
        db.TursoDatabase(url, TOKEN).execute("SELECT 1")
    assert str(caught.value) == "Turso returned an unexpected reply"


def test_turso_redirect_is_not_followed_so_the_token_never_reaches_another_host(fake_turso):
    # [A1] urllib follows a 302 on POST as a GET and keeps the Authorization header,
    # so a redirect to any plain-http host would carry the token unencrypted.
    _, elsewhere = fake_turso("someone-else")
    url, server = fake_turso(TOKEN)
    server.redirect_to = elsewhere.url + "/steal"
    with pytest.raises(db.TursoError):
        db.TursoDatabase(url, TOKEN).execute("SELECT 1")
    assert all(TOKEN not in (header or "") for header in elsewhere.authorizations)


@pytest.mark.parametrize(
    "names, expected",
    [
        (["0001_create_runs.sql", "create_more.sql"], "bad migration file name: create_more.sql"),
        (["0001_Create-Runs.sql"], "bad migration file name: 0001_Create-Runs.sql"),
        (["0001_create_runs.sql", "0001_create_plans.sql"], "duplicate migration number"),
    ],
)
def test_misnamed_or_duplicate_migration_files_are_rejected_before_anything_runs(tmp_path, names, expected):
    _assert_rejected_before_anything_runs(tmp_path, {name: "CREATE TABLE x (id INTEGER);" for name in names}, expected)


@pytest.mark.parametrize("control", ["COMMIT;", "begin transaction;", "-- tidy up\nROLLBACK;", "SAVEPOINT s;"])
def test_a_migration_that_manages_its_own_transaction_is_rejected_before_anything_runs(tmp_path, control):
    files = {"0001_create_x.sql": "CREATE TABLE x (id INTEGER);", "0002_more.sql": f"CREATE TABLE y (id INTEGER);\n{control}"}
    _assert_rejected_before_anything_runs(tmp_path, files, "must not manage transactions: 0002_more.sql")


def _assert_rejected_before_anything_runs(tmp_path, files, expected):
    migrations = tmp_path / "migrations"
    migrations.mkdir()
    for name, sql in files.items():
        (migrations / name).write_text(sql, encoding="utf-8")
    database = db.connect({}, local_path=tmp_path / "cadence.db")
    with pytest.raises(db.MigrationError, match=expected):
        db.apply_migrations(database, migrations)
    assert database.execute("SELECT name FROM sqlite_master WHERE name = 'x'") == []


CORE_TABLES = {"users", "plans", "life_events", "adjustments", "workouts", "feedback"}


def _count(database, table):
    return database.execute(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]


def test_core_tables_apply_once_and_refuse_broken_links_duplicate_live_workouts_and_bad_feedback(both_backends_db):
    database, backend_name, _, _ = both_backends_db

    # The real migrations folder builds the six core tables, once.
    assert db.apply_migrations(database) == [
        "0001_create_core_tables.sql",
        "0002_add_strength_days_to_plans.sql",
        "0003_add_paused_on_to_plans.sql",
        "0004_add_plan_reasons.sql",
        "0005_add_activity_details_to_workouts.sql",
        "0006_create_plan_weeks.sql",
        "0007_create_plan_generation_runs.sql",
        "0008_add_coros_synced_at_to_users.sql",
        "0009_create_check_ins.sql",
        "0010_create_calendar_sync_locks.sql",
        "0011_add_coach_asked_at_to_adjustments.sql",
        "0012_add_push_reminders_to_users.sql",
        "0013_add_reminder_on_to_users.sql",
        "0014_create_daily_signals.sql",
        "0015_create_period_starts.sql",
        "0016_create_shoes.sql",
        "0017_create_exercise_catalog.sql",
        "0018_add_benchmark_distance_to_workouts.sql",
        "0019_create_strength_workouts.sql",
        "0020_create_strength_pushes.sql",
        "0021_create_account_logins.sql",
        "0022_add_claimed_at_to_check_ins.sql",
        "0023_add_heart_rate_to_users.sql",
        "0024_create_push_tokens.sql",
        "0025_add_progression_to_plans.sql",
        "0026_add_strength_session_minutes.sql",
        "0028_create_pace_changes.sql",
        "0029_create_ease_offer_dismissals.sql",
        "0030_create_watch_entries.sql",
        "0031_add_plan_first_day.sql",
        "0032_create_strength_push_history.sql",
        "0033_create_coach_usage.sql",
        "0034_remove_slashes_from_saved_titles.sql",
        "0035_add_pain_report_to_feedback.sql",
        "0036_add_strength_goal_to_plans.sql",
        "0037_add_watch_walk_to_workouts.sql",
        MOVE_MIGRATION,
        "0039_add_source_to_period_starts.sql",
        "0040_add_effort_rating_to_workouts.sql",
    ]
    assert db.apply_migrations(database) == []
    tables = {row["name"] for row in database.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert CORE_TABLES <= tables
    # Today's ease-the-plan read finds her ratings by user (migration 0029).
    assert database.execute("SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'feedback_by_user_felt'")

    user_id, plan_id = _new_id(), _new_id()
    first_id, done_id = _new_id(), _new_id()
    database.batch([
        _user(user_id),
        _plan(plan_id, user_id),
        _workout(user_id, plan_id, workout_id=first_id),
        # A done run on another day, carrying its COROS activity id.
        _workout(user_id, plan_id, day="2026-11-18", status="completed", coros_activity_id="coros-act-1",
                 workout_id=done_id),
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


def _life_event(user_id, kind="sick"):
    return (
        "INSERT INTO life_events (id, user_id, kind, start_date, created_at) VALUES (?, ?, ?, '2026-11-19', ?)",
        (_new_id(), user_id, kind, CREATED_AT),
    )


def test_single_execute_calls_also_refuse_missing_references(both_backends_db):
    # [A1] Foreign keys hold on a lone `execute`, not just inside `batch`.
    database, backend_name, _, _ = both_backends_db
    user_id, plan_id = seed_user_with_plan(database)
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


def test_a_batch_with_one_broken_link_saves_none_of_its_rows(both_backends_db):
    # [A2] A user plus a workout on a missing plan, in one batch: the user isn't saved either.
    database, _, _, _ = both_backends_db
    db.apply_migrations(database)
    user_id = _new_id()
    with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
        database.batch([_user(user_id), _workout(user_id, _new_id())])
    assert _count(database, "users") == 0
    assert _count(database, "workouts") == 0


def test_a_batch_returns_its_last_statements_rows_read_inside_the_transaction(both_backends_db):
    database, _, _, _ = both_backends_db
    db.apply_migrations(database)
    assert database.batch([_user(_new_id()), ("SELECT COUNT(*) AS users FROM users", ())]) == [{"users": 1}]
    assert database.batch([_user(_new_id())]) == []


def test_read_many_returns_each_reads_rows_in_order_in_one_trip(both_backends_db):
    database, backend_name, server, _ = both_backends_db
    db.apply_migrations(database)
    database.batch([_user(_new_id()), _user(_new_id())])
    requests_before = len(server.requests) if server else 0

    rows = database.read_many([("SELECT COUNT(*) AS users FROM users", ()),
                               ("SELECT ? AS echoed", ("hi",)),
                               ("SELECT id FROM users WHERE id = ?", ("nobody",))])

    assert rows == [[{"users": 2}], [{"echoed": "hi"}], []]
    if server:
        assert len(server.requests) == requests_before + 1


def test_read_many_raises_the_failing_reads_sql_error(both_backends_db):
    database, _, _, _ = both_backends_db
    db.apply_migrations(database)
    with pytest.raises((sqlite3.OperationalError, db.TursoSqlError)):
        database.read_many([("SELECT 1 AS one", ()), ("SELECT * FROM no_such_table", ())])


def test_adjustments_refuse_a_missing_life_event_and_accept_a_real_one(both_backends_db):
    # [A3]
    database, _, _, _ = both_backends_db
    user_id, plan_id = seed_user_with_plan(database)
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
        ("completed", "planned", False),  # a completed run is still the day's live workout
        ("planned", "completed", False),
        ("skipped", "planned", True),  # skipped, missed and replaced days can be planned again
        ("missed", "planned", True),
        ("replaced", "planned", True),
        ("planned", "skipped", True),
    ],
)
def test_only_planned_or_done_count_as_the_days_live_workout(backend_db, first_status, second_status, accepted):
    # [A4]
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database)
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
    first_user, first_plan = seed_user_with_plan(database)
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
    user_id, _ = seed_user_with_plan(database, status=existing_status)
    second = _plan(_new_id(), user_id, status=new_status)
    if accepted:
        database.batch([second])
        assert _count(database, "plans") == 2
    else:
        with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
            database.batch([second])
        assert _count(database, "plans") == 1


def _plan_generation_run(user_id, status="done", step="syncing", watch_synced=None):
    return (
        "INSERT INTO plan_generation_runs (id, user_id, status, step, goal_json, watch_synced, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, '{}', ?, ?, ?)",
        (_new_id(), user_id, status, step, watch_synced, CREATED_AT, CREATED_AT),
    )


def test_values_outside_the_allowed_lists_are_refused(backend_db):
    # [A7] Each CHECK refuses a value the app never sends; the edges of days_per_week are kept.
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database)

    def finished(days):  # a finished plan, so the one-active-plan rule doesn't interfere
        return _plan(_new_id(), user_id, status="finished", days_per_week=days)

    database.batch([finished(1), finished(7)])

    refused = {
        "days_per_week 0": finished(0),
        "days_per_week 8": finished(8),
        "strength_days_per_week -1": ("UPDATE plans SET strength_days_per_week = -1 WHERE id = ?", (plan_id,)),
        "run 5 + strength 3": (
            "UPDATE plans SET days_per_week = 5, strength_days_per_week = 3 WHERE id = ?",
            (plan_id,),
        ),
        "goal_type marathon": _plan(_new_id(), user_id, status="finished", goal_type="marathon"),
        "plan status archived": _plan(_new_id(), user_id, status="archived"),
        "workout type swim": _workout(user_id, None, type="swim"),
        "workout status cancelled": _workout(user_id, None, status="cancelled"),
        "skip_reason lazy": _workout(user_id, None, skip_reason="lazy"),
        "life event kind cold": _life_event(user_id, kind="cold"),
        "adjustment source manual": _adjustment(_new_id(), user_id, plan_id, source="manual"),
        "adjustment kind holiday": _adjustment(_new_id(), user_id, plan_id, kind="holiday"),
        "used_ai 2": _adjustment(_new_id(), user_id, plan_id, used_ai=2),
        "units m": (
            "INSERT INTO users (id, email, units, created_at) VALUES (?, ?, 'm', ?)",
            (_new_id(), "units@example.test", CREATED_AT),
        ),
        "sex other": (
            "INSERT INTO users (id, email, sex, created_at) VALUES (?, ?, 'other', ?)",
            (_new_id(), "sex@example.test", CREATED_AT),
        ),
        "running_background elite": (
            "UPDATE users SET running_background = 'elite' WHERE id = ?", (user_id,)),
        "runs_per_week_now 8": ("UPDATE users SET runs_per_week_now = 8 WHERE id = ?", (user_id,)),
        "plan build status queued": _plan_generation_run(user_id, status="queued"),
        "plan build step resting": _plan_generation_run(user_id, step="resting"),
        "plan build watch_synced 2": _plan_generation_run(user_id, watch_synced=2),
        "duplicate email": _user(user_id)[0:1] + ((_new_id(), f"{user_id}@example.test", CREATED_AT),),
    }
    for case, statement in refused.items():
        with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
            database.batch([statement])
            pytest.fail(f"{backend_name}: {case} was accepted")
    assert _count(database, "plans") == 3
    # A plan saved without strength days has none.
    assert database.execute("SELECT strength_days_per_week FROM plans WHERE id = ?", (plan_id,)) == [
        {"strength_days_per_week": 0}
    ]


def test_adding_strength_days_keeps_existing_plans_with_none(both_backends_db, tmp_path):
    # Jas's Turso database already holds plans when 0002 lands; even a 7-run plan must survive it.
    database = both_backends_db[0]
    only_0001 = tmp_path / "migrations"
    only_0001.mkdir()
    core = db.MIGRATIONS_DIR / "0001_create_core_tables.sql"
    (only_0001 / core.name).write_text(core.read_text(encoding="utf-8"), encoding="utf-8")
    db.apply_migrations(database, only_0001)
    user_id, active_id, seven_id = _new_id(), _new_id(), _new_id()
    database.batch([
        _user(user_id),
        _plan(active_id, user_id),
        _plan(seven_id, user_id, status="finished", days_per_week=7),
    ])

    assert db.apply_migrations(database) == [
        "0002_add_strength_days_to_plans.sql", "0003_add_paused_on_to_plans.sql", "0004_add_plan_reasons.sql",
        "0005_add_activity_details_to_workouts.sql", "0006_create_plan_weeks.sql",
        "0007_create_plan_generation_runs.sql", "0008_add_coros_synced_at_to_users.sql", "0009_create_check_ins.sql",
        "0010_create_calendar_sync_locks.sql", "0011_add_coach_asked_at_to_adjustments.sql",
        "0012_add_push_reminders_to_users.sql", "0013_add_reminder_on_to_users.sql",
        "0014_create_daily_signals.sql", "0015_create_period_starts.sql", "0016_create_shoes.sql",
        "0017_create_exercise_catalog.sql", "0018_add_benchmark_distance_to_workouts.sql",
        "0019_create_strength_workouts.sql", "0020_create_strength_pushes.sql", "0021_create_account_logins.sql",
        "0022_add_claimed_at_to_check_ins.sql", "0023_add_heart_rate_to_users.sql", "0024_create_push_tokens.sql",
        "0025_add_progression_to_plans.sql",
        "0026_add_strength_session_minutes.sql", "0028_create_pace_changes.sql",
        "0029_create_ease_offer_dismissals.sql", "0030_create_watch_entries.sql", "0031_add_plan_first_day.sql",
        "0032_create_strength_push_history.sql", "0033_create_coach_usage.sql", "0034_remove_slashes_from_saved_titles.sql",
        "0035_add_pain_report_to_feedback.sql", "0036_add_strength_goal_to_plans.sql",
        "0037_add_watch_walk_to_workouts.sql", MOVE_MIGRATION, "0039_add_source_to_period_starts.sql",
        EFFORT_MIGRATION]

    # Plans saved before the strength session length was a choice count as 30 min.
    rows = database.execute("SELECT id, days_per_week, strength_days_per_week, strength_session_minutes FROM plans"
                            " ORDER BY days_per_week")
    assert rows == [
        {"id": active_id, "days_per_week": 4, "strength_days_per_week": 0, "strength_session_minutes": 30},
        {"id": seven_id, "days_per_week": 7, "strength_days_per_week": 0, "strength_session_minutes": 30},
    ]


def test_adding_heart_rate_sets_only_jas_row_and_refuses_a_max_not_above_lthr(both_backends_db, tmp_path):
    # Jas's row holds the values her bands were built from; anyone else starts without (no heart-rate targets).
    database = both_backends_db[0]
    _apply_migrations_before(database, tmp_path, "0023_add_heart_rate_to_users.sql")
    jas, partner = "d95e34e8-9031-707a-8147-2f934cfad0f0", _new_id()
    database.batch([_user(jas), _user(partner)])

    assert db.apply_migrations(database)[0] == "0023_add_heart_rate_to_users.sql"

    rows = database.execute("SELECT id, lthr_bpm, max_hr_bpm FROM users")
    assert {row["id"]: (row["lthr_bpm"], row["max_hr_bpm"]) for row in rows} == {
        jas: (153, 169), partner: (None, None)}
    for lthr, max_hr in [(160, 160), (90, 169), (153, 240)]:
        with pytest.raises((sqlite3.IntegrityError, db.TursoSqlError)):
            database.execute("UPDATE users SET lthr_bpm = ?, max_hr_bpm = ? WHERE id = ?", (lthr, max_hr, partner))


def test_creating_push_tokens_copies_each_saved_phone_and_a_deleted_person_takes_theirs_along(both_backends_db, tmp_path):
    database = both_backends_db[0]
    _apply_migrations_before(database, tmp_path, "0024_create_push_tokens.sql")
    jas, partner, no_phone = _new_id(), _new_id(), _new_id()
    database.batch([_user(jas), _user(partner), _user(no_phone)])
    for user_id, token in ((jas, "ExponentPushToken[jas]"), (partner, "ExponentPushToken[partner]")):
        database.execute("UPDATE users SET push_token = ? WHERE id = ?", (token, user_id))

    assert db.apply_migrations(database) == [
        "0024_create_push_tokens.sql", "0025_add_progression_to_plans.sql", "0026_add_strength_session_minutes.sql",
        "0028_create_pace_changes.sql", "0029_create_ease_offer_dismissals.sql",
        "0030_create_watch_entries.sql", "0031_add_plan_first_day.sql", "0032_create_strength_push_history.sql",
        "0033_create_coach_usage.sql", "0034_remove_slashes_from_saved_titles.sql",
        "0035_add_pain_report_to_feedback.sql", "0036_add_strength_goal_to_plans.sql",
        "0037_add_watch_walk_to_workouts.sql", MOVE_MIGRATION, "0039_add_source_to_period_starts.sql",
        EFFORT_MIGRATION]

    rows = database.execute("SELECT token, user_id FROM push_tokens ORDER BY token")
    assert [(row["token"], row["user_id"]) for row in rows] == [
        ("ExponentPushToken[jas]", jas), ("ExponentPushToken[partner]", partner)]
    database.execute("DELETE FROM users WHERE id = ?", (partner,))
    assert [row["user_id"] for row in database.execute("SELECT user_id FROM push_tokens")] == [jas]


def test_adding_progression_makes_existing_plans_balanced_with_no_cap_and_refuses_unknown_values(both_backends_db, tmp_path):
    database = both_backends_db[0]
    _apply_migrations_before(database, tmp_path, "0025_add_progression_to_plans.sql")
    user_id, plan_id = _new_id(), _new_id()
    database.batch([_user(user_id), _plan(plan_id, user_id)])

    assert db.apply_migrations(database)[0] == "0025_add_progression_to_plans.sql"

    assert database.execute("SELECT progression, max_run_min FROM plans") == [
        {"progression": "balanced", "max_run_min": None}]
    for column, value in [("progression", "fast"), ("max_run_min", 19), ("max_run_min", 181)]:
        with pytest.raises((sqlite3.IntegrityError, db.TursoSqlError)):
            database.execute(f"UPDATE plans SET {column} = ? WHERE id = ?", (value, plan_id))


def test_creating_the_strength_push_history_copies_every_send(both_backends_db, tmp_path):
    database = both_backends_db[0]
    _apply_migrations_before(database, tmp_path, "0032_create_strength_push_history.sql")
    user_id, plan_id, day_id = _new_id(), _new_id(), _new_id()
    push = ("INSERT INTO strength_pushes (id, user_id, strength_workout_id, scheduled_date, name, plan_hash, version,"
            " status, created_at) VALUES (?, ?, ?, '2026-11-20', 'Cadence · 2026-11-20 · Legs', 'hash', 1, 'sent', ?)",
            (_new_id(), user_id, day_id, CREATED_AT))  # the pushes row alone, as before the history
    database.batch([_user(user_id), _plan(plan_id, user_id),
                    old_strength_row(day_id, user_id, plan_id, "2026-11-20", "legs", "planned", None, 30), push])

    assert db.apply_migrations(database)[0] == "0032_create_strength_push_history.sql"

    columns = "id, user_id, scheduled_date, name, plan_hash, version, status, created_at"
    copied = database.execute(f"SELECT {columns} FROM strength_push_history")
    assert copied == database.execute(f"SELECT {columns} FROM strength_pushes") and len(copied) == 1


def test_saved_titles_lose_their_slash_and_the_watch_name_stays(both_backends_db, tmp_path):
    database = both_backends_db[0]
    _apply_migrations_before(database, tmp_path, "0034_remove_slashes_from_saved_titles.sql")
    user_id, plan_id = _new_id(), _new_id()
    watch_name = "Cadence · Walk/run 5 × 3 min · 34 min"
    database.batch([_user(user_id), _plan(plan_id, user_id),
                    ("INSERT INTO workouts (id, user_id, plan_id, scheduled_date, type, title, coros_name, status,"
                     " created_at) VALUES (?, ?, ?, ?, 'walk', 'Walk/run 5 × 3 min', ?, 'planned', ?)",
                     (_new_id(), user_id, plan_id, DAY, watch_name, CREATED_AT)),
                    old_strength_row(_new_id(), user_id, plan_id, DAY, "upper_core", "planned", None, 30,
                                     title="Upper-body/core strength")])

    assert db.apply_migrations(database)[0] == "0034_remove_slashes_from_saved_titles.sql"

    assert database.execute("SELECT title, coros_name FROM workouts WHERE type = 'run'") == [
        {"title": "Walk-run 5 × 3 min", "coros_name": watch_name}]
    assert database.execute("SELECT title FROM workouts WHERE type = 'strength'") == [
        {"title": "Upper-body and core strength"}]


SESSION_COLUMNS = [
    "id", "user_id", "plan_id", "adjustment_id", "created_at", "type", "session_type", "scheduled_date", "title",
    "why_today", "status", "skip_reason", "steps_json", "planned_duration_seconds", "planned_distance_km",
    "actual_started_at", "actual_duration_seconds", "actual_distance_km", "actual_avg_hr", "actual_splits_json",
    "benchmark_distance_metres", "coros_name", "coros_activity_id"]


def test_moving_sessions_puts_every_run_walk_and_strength_day_in_one_workouts_table_keeping_ids_and_links(
        backend_db, tmp_path):
    database = backend_db[0]
    _apply_migrations_before(database, tmp_path, MOVE_MIGRATION)
    user_id, plan_id, expected, links = seed_old_session_layout(database)
    feedback_before = database.execute("SELECT * FROM feedback ORDER BY id")
    pushes_before = database.execute("SELECT * FROM strength_pushes ORDER BY id")

    assert db.apply_migrations(database)[:1] == [MOVE_MIGRATION]

    # One table with exactly the agreed columns, every session in it under its old id, mapped by the move's rules.
    # (0040, applied after it, adds the effort rating at the end.)
    assert [row["name"] for row in database.execute("PRAGMA table_info(workouts)")] == SESSION_COLUMNS + [
        "effort_rating"]
    checked = list(next(iter(expected.values())))
    moved = {row["id"]: {column: row[column] for column in checked}
             for row in database.execute(f"SELECT id, {', '.join(checked)} FROM workouts")}
    assert moved == expected

    # Every other value comes across unchanged, under its new name where it has one (results, heart rate, splits,
    # the watch's name and link, WHY TODAY, the plan and adjustment links, when it was saved).
    saved = {row["id"]: row for row in database.execute("SELECT * FROM workouts")}
    new_names = {"planned_duration_s": "planned_duration_seconds", "actual_duration_s": "actual_duration_seconds",
                 "benchmark_distance_m": "benchmark_distance_metres", "focus": "session_type",
                 "plan_json": "steps_json"}
    mapped = {"type", "session_type", "status", "watch_walk", "focus", "session_minutes"}  # the rules above
    for table in ("legacy_workouts", "legacy_strength_workouts"):
        for old in database.execute(f"SELECT * FROM {table}"):
            carried = {new_names.get(column, column): value for column, value in old.items() if column not in mapped}
            assert {column: saved[old["id"]][column] for column in carried} == carried, table

    # Feedback (her note and pain report too) and the GM2 sends keep every value and still point at the same
    # sessions, through links to the new table.
    assert database.execute("SELECT * FROM feedback ORDER BY id") == feedback_before
    assert [row["workout_id"] for row in feedback_before] == [links["feedback"]]
    assert database.execute("SELECT * FROM strength_pushes ORDER BY id") == [
        {("workout_id" if column == "strength_workout_id" else column): value for column, value in row.items()}
        for row in pushes_before]
    assert {row["strength_workout_id"] for row in pushes_before} == {links["push"]}
    for table in ("feedback", "strength_pushes"):
        [schema] = database.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (table,))
        assert "REFERENCES workouts(id)" in schema["sql"] and "legacy" not in schema["sql"]
    assert database.execute("PRAGMA foreign_key_check") == []
    assert database.execute("PRAGMA integrity_check") == [{"integrity_check": "ok"}]

    # The safety copy keeps the old rows; the runs-only list holds runs, never a walk or a strength day.
    assert _count(database, "legacy_workouts") == 8 and _count(database, "legacy_strength_workouts") == 4
    runs = {row["id"] for row in database.execute("SELECT id FROM run_workouts")}
    assert runs == {session_id for session_id, row in expected.items() if row["type"] == "run"}

    # One live plan session per type a day (a run and a strength day share 20 Nov), and only the known types.
    def new_session(day, type, session_type=None):
        return ("INSERT INTO workouts (id, user_id, plan_id, scheduled_date, type, session_type, title, status,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, 'Extra', 'planned', ?)",
                (_new_id(), user_id, plan_id, day, type, session_type, CREATED_AT))
    for refused in (new_session("2026-11-20", "run", "easy_run"), new_session("2026-11-29", "yoga")):
        with pytest.raises((sqlite3.IntegrityError, db.TursoSqlError)):
            database.execute(*refused)
    database.execute("INSERT INTO workout_types (type) VALUES ('yoga')")
    database.execute(*new_session("2026-11-29", "yoga"))


EFFORT_MIGRATION = "0040_add_effort_rating_to_workouts.sql"

# The feedback save as the server code before the five-step rating writes it: during a release that code keeps
# running on the new database and writes only `feedback.felt`.
_OLD_CODE_FEEDBACK_SAVE = (
    "INSERT INTO feedback (id, user_id, workout_id, felt, note, created_at) VALUES (?, ?, ?, ?, ?, ?)"
    " ON CONFLICT(workout_id) DO UPDATE SET felt = excluded.felt, note = excluded.note")


def test_the_five_step_effort_rating_is_copied_from_old_ratings_and_old_code_saves_still_reach_it(
        backend_db, tmp_path):
    database = backend_db[0]
    _apply_migrations_before(database, tmp_path, EFFORT_MIGRATION)
    user_id = _new_id()
    runs = {name: _new_id() for name in ("easy", "just_right", "hard", "unrated", "later")}
    database.batch([_user(user_id)] + [
        _workout(user_id, None, day=f"2026-11-{17 + i}", status="completed", workout_id=workout_id)
        for i, workout_id in enumerate(runs.values())] + [
        _feedback(user_id, runs[felt], felt) for felt in ("easy", "just_right", "hard")])

    assert db.apply_migrations(database)[0] == EFFORT_MIGRATION

    def ratings():
        # Through the runs view, as every reader does: the new field must show up there on Turso too.
        rows = database.execute("SELECT id, effort_rating FROM run_workouts WHERE user_id = ?", (user_id,))
        by_id = {row["id"]: row["effort_rating"] for row in rows}
        return {name: by_id[workout_id] for name, workout_id in runs.items()}

    assert ratings() == {"easy": "light", "just_right": "moderate", "hard": "hard", "unrated": None, "later": None}

    # Only the five watch steps (or empty) are allowed.
    for value in ("easy", "great"):
        with pytest.raises((sqlite3.IntegrityError, db.TursoError)):
            database.execute("UPDATE workouts SET effort_rating = ? WHERE id = ?", (value, runs["unrated"]))

    def old_code_save(name, felt, note=None):
        database.execute(_OLD_CODE_FEEDBACK_SAVE, (_new_id(), user_id, runs[name], felt, note, CREATED_AT))

    # Old code's first save and its overwrite both reach the new field.
    old_code_save("later", "just_right")
    old_code_save("easy", "hard")
    # A Max Effort saved by the new code, then an old app re-saving it (its nearest, hard) with a note: kept.
    database.execute("UPDATE workouts SET effort_rating = 'max_effort' WHERE id = ?", (runs["hard"],))
    old_code_save("hard", "hard", note="windy")
    assert ratings() == {"easy": "hard", "just_right": "moderate", "hard": "max_effort", "unrated": None,
                         "later": "moderate"}

    # A different old rating does replace it.
    old_code_save("hard", "easy")
    assert ratings()["hard"] == "light"

    # Each of the five steps survives an old app re-saving its nearest old rating, and an old rating that isn't its
    # nearest replaces it (the card's table: Very Light and Light are easy, Max Effort and Hard are hard).
    nearest = {"very_light": "easy", "light": "easy", "moderate": "just_right", "hard": "hard", "max_effort": "hard"}
    from_felt = {"easy": "light", "just_right": "moderate", "hard": "hard"}
    for effort_rating, felt in nearest.items():
        for old_rating in from_felt:
            database.execute("UPDATE workouts SET effort_rating = ? WHERE id = ?", (effort_rating, runs["hard"]))
            old_code_save("hard", old_rating)
            expected = effort_rating if old_rating == felt else from_felt[old_rating]
            assert ratings()["hard"] == expected, (effort_rating, old_rating)


def test_turso_refusing_the_foreign_keys_pragma_raises_instead_of_writing_unchecked(fake_turso, monkeypatch):
    # [A8] If Turso rejects the pragma, nothing is written with foreign keys silently off.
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
