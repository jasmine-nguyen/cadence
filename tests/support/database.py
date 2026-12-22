"""Shared database fixtures: `backend_db` runs a test once on the local SQLite file and once on the fake Turso."""

import pytest

from backend import db

TOKEN = "turso-secret-token-123"


def local_connection(local_file):
    """A connection to the local SQLite file, as `backend_db`'s local back end opens it."""
    return db.connect({"TURSO_DATABASE_URL": "", "TURSO_AUTH_TOKEN": ""}, local_path=local_file)


@pytest.fixture(params=["local", "turso"])
def backend_db(request, tmp_path, fake_turso):
    """Yield (database, name, fake server or None, local file path) for each back end, via `connect`."""
    local_file = tmp_path / "data" / "cadence.db"
    if request.param == "local":
        return local_connection(local_file), "local", None, local_file
    url, server = fake_turso(TOKEN)
    database = db.connect({"TURSO_DATABASE_URL": url, "TURSO_AUTH_TOKEN": TOKEN}, local_path=local_file)
    return database, "turso", server, local_file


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
    return "UPDATE workouts SET status = 'done' WHERE id = ?", (workout_id,)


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
