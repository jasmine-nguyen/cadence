"""The database: one code path to Turso (over HTTPS) or a local SQLite file, plus migrations.

`connect(secrets)` gives Turso when `TURSO_DATABASE_URL` is set, otherwise the local file
`backend/.data/cadence.db`. Both back ends offer the same `execute` and `batch`.

Turso is reached with Hrana-over-HTTP (`POST /v2/pipeline`) using only the standard
library: libsql has no linux/arm64 wheel for the Lambda. Errors never contain the
URL, the token or SQL arguments.

Foreign keys are enforced on both back ends: SQLite only checks them with
`PRAGMA foreign_keys = ON`, so it is set at local connect and sent in every Turso pipeline.

Migrations are numbered SQL files (`0001_create_runs.sql`) in `backend/migrations/`,
applied in order, once each, each file all-or-nothing, recorded in `schema_migrations`.

Releases apply pending migrations before the new code goes live (`.github/workflows/deploy.yml`).
Run `python -m backend.db` from the repo root to apply them and check the connection by hand (with the main
checkout's `.env`, that's prod; `--help` and an unknown flag exit before anything connects).
Turso keys missing from `.env` are taken from the environment. `--require-turso` (the release's
flag) exits 1 instead of falling back to the local file when no Turso URL is set.
"""

import argparse
import base64
import json
import re
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from backend.secrets import fill_from_env, get_secrets

DEFAULT_LOCAL_PATH = Path(__file__).parent / ".data" / "cadence.db"
MIGRATIONS_DIR = Path(__file__).parent / "migrations"

_MIGRATION_NAME = re.compile(r"^\d{4}_[a-z0-9_]+\.sql$")
_LOCAL_HOSTS = {"127.0.0.1", "localhost"}
_TRANSACTION_CONTROL = re.compile(r"^(BEGIN|COMMIT|END|ROLLBACK|SAVEPOINT|RELEASE)\b", re.I)
TURSO_TIMEOUT_SECONDS = 15
_FOREIGN_KEYS_ON = "PRAGMA foreign_keys = ON"


class TursoError(Exception):
    """A Turso request failed. Messages are fixed and never contain the URL, token or arguments."""


class TursoSqlError(TursoError):
    """Turso ran the SQL and refused it (e.g. a constraint failed): nothing in that batch was saved."""


class MigrationError(Exception):
    """A migration file is misnamed, duplicates another's number, or manages its own transaction."""


class Database(Protocol):
    def execute(self, sql: str, params: Sequence = ()) -> list[dict[str, Any]]:
        """Run one statement; return its rows as column -> value dicts."""

    def batch(self, statements: list[tuple[str, Sequence]]) -> list[dict[str, Any]]:
        """Run the statements in one transaction: all or nothing. Returns the last statement's rows, so a final
        SELECT reads the saved state in the same trip ([] after a write)."""

    def read_many(self, statements: list[tuple[str, Sequence]]) -> list[list[dict[str, Any]]]:
        """Run independent reads in one trip (no transaction); return each statement's rows, in order."""


class LocalDatabase:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, isolation_level=None)  # autocommit; batch BEGINs itself
        self._conn.row_factory = sqlite3.Row
        self._conn.execute(_FOREIGN_KEYS_ON)  # per connection; no transaction is open yet

    def execute(self, sql: str, params: Sequence = ()) -> list[dict[str, Any]]:
        return [dict(row) for row in self._conn.execute(sql, tuple(params)).fetchall()]

    def batch(self, statements: list[tuple[str, Sequence]]) -> list[dict[str, Any]]:
        self._conn.execute("BEGIN")
        try:
            rows: list[dict[str, Any]] = []
            for sql, params in statements:
                rows = [dict(row) for row in self._conn.execute(sql, tuple(params)).fetchall()]
            self._conn.execute("COMMIT")
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        return rows

    def read_many(self, statements: list[tuple[str, Sequence]]) -> list[list[dict[str, Any]]]:
        return [self.execute(sql, params) for sql, params in statements]


def _turso_base_url(raw: str) -> str:
    url = raw.strip()
    if url.startswith("libsql://"):
        url = "https://" + url[len("libsql://") :]
    parts = urllib.parse.urlsplit(url)
    secure = parts.scheme == "https" and parts.hostname
    local = parts.scheme == "http" and parts.hostname in _LOCAL_HOSTS
    if not (secure or local):
        raise TursoError("Turso URL must use https")
    return url.rstrip("/")


def _to_hrana(value: Any) -> dict[str, Any]:
    if value is None:
        return {"type": "null"}
    if isinstance(value, (bool, int)):
        return {"type": "integer", "value": str(int(value))}
    if isinstance(value, float):
        return {"type": "float", "value": value}
    if isinstance(value, str):
        return {"type": "text", "value": value}
    if isinstance(value, (bytes, bytearray)):
        return {"type": "blob", "base64": base64.b64encode(value).decode()}
    raise TypeError(f"unsupported SQL argument type: {type(value).__name__}")


def _from_hrana(value: dict[str, Any]) -> Any:
    kind = value["type"]
    if kind == "null":
        return None
    if kind == "integer":
        return int(value["value"])
    if kind == "float":
        return float(value["value"])
    if kind == "text":
        return value["value"]
    if kind == "blob":
        text = value["base64"]
        return base64.b64decode(text + "=" * (-len(text) % 4))  # servers may drop the padding
    raise TypeError("unknown Hrana value type")


def _stmt(sql: str, params: Sequence) -> dict[str, Any]:
    return {"sql": sql, "args": [_to_hrana(v) for v in params]}


def _row_dict(names: list[str], values: list[Any]) -> dict[str, Any]:
    """Columns sharing a name keep the first value, as sqlite3.Row does locally."""
    row: dict[str, Any] = {}
    for name, value in zip(names, values):
        row.setdefault(name, value)
    return row


def _result_rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    """A Hrana statement result's rows as dicts."""
    names = [col["name"] for col in result["cols"]]
    return [_row_dict(names, [_from_hrana(v) for v in row]) for row in result["rows"]]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would resend the bearer token to a host nobody checked, so refuse it."""

    def redirect_request(self, *args, **kwargs):
        return None  # urllib then raises HTTPError with the 3xx code


# Shared by every HTTPS call that sends a secret (Turso, Expo push).
NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirect)


def _sql_error(error: dict[str, Any]) -> TursoSqlError:
    # SQLite messages name tables and columns, never argument values.
    return TursoSqlError(f"Turso SQL error: {error.get('code')}: {error.get('message')}")


class TursoDatabase:
    def __init__(self, url: str, token: str):
        self._endpoint = _turso_base_url(url) + "/v2/pipeline"
        if not token:
            raise TursoError("TURSO_AUTH_TOKEN is not set")
        self._token = token

    def _pipeline(self, request: dict[str, Any]) -> dict[str, Any]:
        """Send one request (after the foreign-keys pragma, before close); return its `response`."""
        # Each HTTP pipeline is a fresh stream, and the pragma is a no-op inside BEGIN,
        # so it goes as its own request ahead of every execute or batch.
        pragma = {"type": "execute", "stmt": {"sql": _FOREIGN_KEYS_ON}}
        body = json.dumps({"requests": [pragma, request, {"type": "close"}]}).encode()
        http_request = urllib.request.Request(
            self._endpoint,
            data=body,
            method="POST",
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
        )
        try:
            with NO_REDIRECT_OPENER.open(http_request, timeout=TURSO_TIMEOUT_SECONDS) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise TursoError(f"Turso request failed: HTTP {error.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise TursoError("Turso unreachable") from None
        try:
            pragma_result, result = json.loads(raw)["results"][:2]
            for reply in (pragma_result, result):
                if reply["type"] == "error":
                    raise _sql_error(reply["error"])
            return result["response"]
        except (ValueError, KeyError, TypeError, IndexError):
            raise TursoError("Turso returned an unexpected reply") from None

    def execute(self, sql: str, params: Sequence = ()) -> list[dict[str, Any]]:
        response = self._pipeline({"type": "execute", "stmt": _stmt(sql, params)})
        try:
            return _result_rows(response["result"])
        except (KeyError, TypeError):
            raise TursoError("Turso returned an unexpected reply") from None

    def batch(self, statements: list[tuple[str, Sequence]]) -> list[dict[str, Any]]:
        # Pipeline steps don't stop on error, so each step runs only if the previous one
        # succeeded, and ROLLBACK runs unless COMMIT did.
        steps: list[dict[str, Any]] = [{"stmt": {"sql": "BEGIN"}}]
        for sql, params in statements:
            steps.append({"stmt": _stmt(sql, params), "condition": {"type": "ok", "step": len(steps) - 1}})
        commit = len(steps)
        steps.append({"stmt": {"sql": "COMMIT"}, "condition": {"type": "ok", "step": commit - 1}})
        steps.append({"stmt": {"sql": "ROLLBACK"}, "condition": {"type": "not", "cond": {"type": "ok", "step": commit}}})

        response = self._pipeline({"type": "batch", "batch": {"steps": steps}})
        try:
            result = response["result"]
            errors, results = result["step_errors"], result["step_results"]
            first_error = next((e for e in errors if e is not None), None)
            committed = results[commit] is not None
            rows = _result_rows(results[commit - 1]) if committed and statements else []
        except (KeyError, TypeError, IndexError):
            raise TursoError("Turso returned an unexpected reply") from None
        if first_error is not None:
            raise _sql_error(first_error)
        if not committed:
            raise TursoError("Turso batch was not committed")
        return rows

    def read_many(self, statements: list[tuple[str, Sequence]]) -> list[list[dict[str, Any]]]:
        # One batch of unconditional steps: each read runs on its own, no BEGIN, so nothing to roll back.
        response = self._pipeline({"type": "batch", "batch": {"steps": [{"stmt": _stmt(sql, params)}
                                                                      for sql, params in statements]}})
        try:
            result = response["result"]
            errors, results = result["step_errors"], result["step_results"]
            first_error = next((e for e in errors if e is not None), None)
            if first_error is None:
                return [_result_rows(rows) for rows in results]
        except (KeyError, TypeError, IndexError):
            raise TursoError("Turso returned an unexpected reply") from None
        raise _sql_error(first_error)


def connect(secrets: dict[str, str], local_path: Path = DEFAULT_LOCAL_PATH) -> Database:
    """Turso when `TURSO_DATABASE_URL` is set in `secrets`, otherwise the local SQLite file."""
    url = (secrets.get("TURSO_DATABASE_URL") or "").strip()
    if url:
        return TursoDatabase(url, (secrets.get("TURSO_AUTH_TOKEN") or "").strip())
    return LocalDatabase(local_path)


def backend_name(database: Database) -> str:
    """`turso` or `local`: which back end the tools print first."""
    return "turso" if isinstance(database, TursoDatabase) else "local"


def only_user_id(database: Database) -> str | None:
    """The user's id if `users` holds exactly one row, else None."""
    rows = database.execute("SELECT id FROM users LIMIT 2")
    return rows[0]["id"] if len(rows) == 1 else None


def split_statements(sql: str) -> list[str]:
    """Split a SQL script into statements, keeping `;` inside strings and trigger bodies."""
    statements, buffer = [], ""
    for chunk in sql.split(";"):
        buffer += chunk + ";"
        if sqlite3.complete_statement(buffer):
            statements.append(buffer)
            buffer = ""
    statements.append(buffer)  # trailing text with no final `;`
    return [s.strip() for s in statements if _has_code(s)]


def _has_code(statement: str) -> bool:
    """False for parts that are only whitespace, comments or `;`."""
    return bool(_strip_comments(statement).replace(";", "").strip())


def _strip_comments(statement: str) -> str:
    return re.sub(r"--[^\n]*|/\*.*?\*/", "", statement, flags=re.S)


def _migration_files(migrations_dir: Path) -> list[Path]:
    files = sorted(migrations_dir.glob("*.sql"))
    numbers: set[str] = set()
    for path in files:
        if not _MIGRATION_NAME.match(path.name):
            raise MigrationError(f"bad migration file name: {path.name}")
        number = path.name[:4]
        if number in numbers:
            raise MigrationError(f"duplicate migration number: {path.name}")
        numbers.add(number)
    return files


def apply_migrations(db: Database, migrations_dir: Path = MIGRATIONS_DIR) -> list[str]:
    """Apply numbered SQL files not yet applied, in order, each all-or-nothing. Return their names."""
    files = _migration_files(migrations_dir)
    scripts = {path.name: split_statements(path.read_text(encoding="utf-8")) for path in files}
    for name, statements in scripts.items():
        # The runner wraps each file in one transaction; a COMMIT inside would keep half a file.
        if any(_TRANSACTION_CONTROL.match(_strip_comments(stmt).strip()) for stmt in statements):
            raise MigrationError(f"migration files must not manage transactions: {name}")
    db.execute("CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
    done = {row["name"] for row in db.execute("SELECT name FROM schema_migrations")}
    applied = []
    for path in files:
        if path.name in done:
            continue
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        statements = [(stmt, ()) for stmt in scripts[path.name]]
        db.batch(statements + [("INSERT INTO schema_migrations (name, applied_at) VALUES (?, ?)", (path.name, now))])
        applied.append(path.name)
    return applied


def main(argv: list[str] | None = None) -> None:
    # Parsed before anything connects: --help or a typo exits here instead of migrating (in the main checkout,
    # .env points at prod).
    parser = argparse.ArgumentParser(prog="python -m backend.db", description=__doc__.splitlines()[0])
    parser.add_argument("--require-turso", action="store_true",
                        help="exit 1 instead of using the local file when no Turso URL is set (the release)")
    args = parser.parse_args(argv)
    try:
        secrets = fill_from_env(get_secrets(), ("TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"))
        # Checked before connect(): the local fallback would create its file.
        if args.require_turso and not (secrets.get("TURSO_DATABASE_URL") or "").strip():
            raise MigrationError("Turso is not configured")
        db = connect(secrets)
        backend = backend_name(db)
        applied = apply_migrations(db)
    except (TursoError, MigrationError, sqlite3.Error) as error:
        print(f"error: {error}", file=sys.stderr)
        sys.exit(1)
    print(f"database: {backend}")
    print(f"applied: {', '.join(applied)}" if applied else "up to date")


if __name__ == "__main__":
    main()
