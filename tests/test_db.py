"""The database module: one code path to Turso (over HTTPS) or a local SQLite file,
plus numbered SQL migrations applied in order, once each, all-or-nothing per file."""

import sqlite3

import pytest

from backend import db

TOKEN = "turso-secret-token-123"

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


@pytest.fixture(params=["local", "turso"])
def backend_db(request, tmp_path, fake_turso):
    """Yield (database, name, fake server or None, local file path) for each back end, via `connect`."""
    local_file = tmp_path / "data" / "cadence.db"
    if request.param == "local":
        database = db.connect({"TURSO_DATABASE_URL": "", "TURSO_AUTH_TOKEN": ""}, local_path=local_file)
        return database, "local", None, local_file
    url, server = fake_turso(TOKEN)
    database = db.connect({"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": TOKEN}, local_path=local_file)
    return database, "turso", server, local_file


def _applied_names(database):
    return [row["name"] for row in database.execute("SELECT name FROM schema_migrations ORDER BY name")]


def test_numbered_migrations_apply_in_order_once_each_and_all_or_nothing_on_both_backends(backend_db, tmp_path):
    database, backend_name, server, local_file = backend_db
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


def _run_cli(monkeypatch, capsys, secrets):
    def fake_get_secrets(*args, **kwargs):
        return dict(secrets)

    monkeypatch.setattr("backend.secrets.get_secrets", fake_get_secrets)
    monkeypatch.setattr(db, "get_secrets", fake_get_secrets, raising=False)
    code = 0
    try:
        db.main()
    except SystemExit as exc:
        code = exc.code or 0
    out = capsys.readouterr()
    return code, out.out, out.err


def test_cli_reports_backend_and_migrations_and_refuses_insecure_url_without_leaking_secrets(
    monkeypatch, capsys, fake_turso
):
    url, server = fake_turso(TOKEN)

    # The Mac connection check against Turso: the repo has no SQL migrations yet, so it's up to date.
    code, out, err = _run_cli(monkeypatch, capsys, {"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": TOKEN})
    assert code == 0, err
    assert "database: turso" in out
    assert "up to date" in out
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


def test_a_new_connection_sees_migrations_applied_by_an_earlier_one(backend_db, tmp_path):
    # [A3] What a run applied survives to the next run (a new process connects afresh).
    database, backend_name, server, local_file = backend_db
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
