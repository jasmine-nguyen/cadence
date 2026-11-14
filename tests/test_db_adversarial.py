"""The database module under hostile input: insecure Turso URLs, failing servers and
misnamed migration files. Errors stay fixed and never carry the URL or token."""

import socket

import pytest

from backend import db

TOKEN = "turso-secret-token-xyz"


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
        ("libsql://cadence-jas.turso.io", "https://cadence-jas.turso.io"),
        ("https://cadence-jas.turso.io/", "https://cadence-jas.turso.io"),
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
