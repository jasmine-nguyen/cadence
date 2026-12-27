"""Shared database fixtures: `backend_db` is the fake Turso, as in production; `both_backends_db` also repeats the test
on the local SQLite file, for `test_db.py`'s connection tests (nothing past `backend/db.py` knows which back end it has)."""

import pytest

from backend import db

TOKEN = "turso-secret-token-123"


@pytest.fixture
def backend_db(tmp_path, fake_turso):
    """(database, name, fake server, local file path) on the fake Turso, via `connect`."""
    local_file = tmp_path / "data" / "cadence.db"
    url, server = fake_turso(TOKEN)
    database = db.connect({"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": TOKEN}, local_path=local_file)
    return database, "turso", server, local_file


@pytest.fixture(params=["local", "turso"])
def both_backends_db(request, tmp_path):
    """`backend_db`'s values on each back end in turn; the local SQLite file has no server (None)."""
    if request.param == "turso":
        return request.getfixturevalue("backend_db")
    local_file = tmp_path / "data" / "cadence.db"
    database = db.connect({"TURSO_DATABASE_URL": "", "TURSO_AUTH_TOKEN": ""}, local_path=local_file)
    return database, "local", None, local_file


class CountingDatabase:
    """A database that counts each trip to it (`execute`, `batch` and `read_many`: one Turso request each)."""

    def __init__(self, database):
        self._database, self.calls = database, 0

    def execute(self, *args, **kwargs):
        self.calls += 1
        return self._database.execute(*args, **kwargs)

    def batch(self, *args, **kwargs):
        self.calls += 1
        return self._database.batch(*args, **kwargs)

    def read_many(self, *args, **kwargs):
        self.calls += 1
        return self._database.read_many(*args, **kwargs)


def saved_done(workout_id):
    """The nightly check saving `workout_id` done: a `RacingDatabase` rival."""
    return "UPDATE workouts SET status = 'completed' WHERE id = ?", (workout_id,)


class RacingDatabase:
    """A database where a rival write (`rival`: sql, params) lands just before each batch (a save) reaches it."""

    def __init__(self, database, rival):
        self._database, self._rival = database, rival

    def execute(self, *args, **kwargs):
        return self._database.execute(*args, **kwargs)

    def read_many(self, *args, **kwargs):
        return self._database.read_many(*args, **kwargs)

    def batch(self, *args, **kwargs):
        self._database.execute(*self._rival)
        return self._database.batch(*args, **kwargs)
