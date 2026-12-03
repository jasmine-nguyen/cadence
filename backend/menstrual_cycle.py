"""Her period starts, logged in the app (ADR-010: cycle data isn't read from COROS).

Only the start days are saved, per user. Health data: never print or log them, and keep them out of errors.
"""

import uuid
from datetime import date, datetime

from backend.db import Database

LISTED_STARTS = 12  # the newest starts the app lists


def read_period_starts(database: Database, user_id: str) -> list[dict]:
    """Her newest logged starts as [{id, date}], newest first."""
    rows = database.execute(
        "SELECT id, start_date FROM period_starts WHERE user_id = ? ORDER BY start_date DESC LIMIT ?",
        (user_id, LISTED_STARTS),
    )
    return [{"id": row["id"], "date": row["start_date"]} for row in rows]


def add_period_start(database: Database, user_id: str, day: date, now: datetime) -> str:
    """Log a start: "ok", or "duplicate" when that day is already logged."""
    added = database.execute(
        "INSERT INTO period_starts (id, user_id, start_date, created_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT(user_id, start_date) DO NOTHING RETURNING id",
        (str(uuid.uuid4()), user_id, day.isoformat(), now.isoformat()),
    )
    return "ok" if added else "duplicate"


def change_period_start(database: Database, user_id: str, start_id: str, day: date) -> str:
    """Move one of her starts to `day`, keeping its id: "ok", "not_found" or "duplicate"."""
    if not database.execute("SELECT id FROM period_starts WHERE id = ? AND user_id = ?", (start_id, user_id)):
        return "not_found"
    moved = database.execute(
        "UPDATE OR IGNORE period_starts SET start_date = ? WHERE id = ? AND user_id = ? RETURNING id",
        (day.isoformat(), start_id, user_id),
    )
    return "ok" if moved else "duplicate"


def delete_period_start(database: Database, user_id: str, start_id: str) -> str:
    """Delete one of her starts: "ok" or "not_found"."""
    deleted = database.execute(
        "DELETE FROM period_starts WHERE id = ? AND user_id = ? RETURNING id", (start_id, user_id))
    return "ok" if deleted else "not_found"
