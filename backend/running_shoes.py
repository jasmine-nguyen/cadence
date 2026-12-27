"""Her running shoes: the current pair, replacing it, and how far it has gone.

COROS has no shoe data (coros-mcp exposes no gear), so Cadence keeps its own: one current pair per user, with a
name, the day it started and the km it had already run. Its distance is that starting km plus her saved `done`
runs from the start day on (plan runs and one-offs, never a walk from the watch), so a run counts once the nightly check has saved it.
The name is her own text: never log it or put it in errors.
"""

import uuid
from datetime import date, datetime

from backend.db import Database
from backend.planned_workouts import runs_only_sql

SHOE_NAME_MAX_CHARS = 40
SHOE_STARTING_KM_MAX = 2000


def read_current_shoe(database: Database, user_id: str) -> dict | None:
    """Her current pair as {id, name, start_date, starting_km}, or None before she adds one."""
    rows = database.execute(
        "SELECT id, name, start_date, starting_km FROM shoes WHERE user_id = ? AND retired_on IS NULL",
        (user_id,),
    )
    return rows[0] if rows else None


def replace_shoe(database: Database, user_id: str, name: str, starting_km: float, today: date,
                 now: datetime) -> dict:
    """Retire her current pair (kept, `retired_on` = today) and start a new one from today, all or nothing."""
    database.batch([
        ("UPDATE shoes SET retired_on = ? WHERE user_id = ? AND retired_on IS NULL", (today.isoformat(), user_id)),
        ("INSERT INTO shoes (id, user_id, name, start_date, starting_km, created_at) VALUES (?, ?, ?, ?, ?, ?)",
         (str(uuid.uuid4()), user_id, name, today.isoformat(), starting_km, now.isoformat())),
    ])
    return read_current_shoe(database, user_id)


def shoe_km(database: Database, user_id: str, shoe: dict) -> float:
    """The pair's starting km plus her done runs from its start day (a run with no distance adds 0), to 1 dp."""
    rows = database.execute(
        "SELECT COALESCE(SUM(actual_distance_km), 0) AS km FROM workouts"
        f" WHERE user_id = ? AND status = 'done' AND {runs_only_sql()} AND scheduled_date >= ?",
        (user_id, shoe["start_date"]),
    )
    return round(shoe["starting_km"] + rows[0]["km"], 1)
