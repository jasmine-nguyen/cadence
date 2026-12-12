"""Post-run feedback ("How did it feel?"): saving her rating and note, and the next run to show after.

No COROS or Claude imports, so the app server's cold start stays light. Notes may hold health
details: never log or print them, and keep them out of errors.
"""

import uuid
from datetime import date, datetime, timedelta

from backend.db import Database
from backend.planned_workouts import planned_minutes, read_planned_workouts

FELT_VALUES = ("easy", "just_right", "hard")
NOTE_MAX_CHARS = 500


def save_feedback(database: Database, user_id: str, workout_id: str, felt: str, note: str | None,
                  now: datetime) -> str:
    """Save (or overwrite) the feedback for one of her done workouts.

    Returns "saved", "not_found" (no such workout for this user) or "not_done". A blank note is
    stored as NULL; overwriting keeps the first save's `created_at`.
    """
    rows = database.execute("SELECT status FROM workouts WHERE id = ? AND user_id = ?", (workout_id, user_id))
    if not rows:
        return "not_found"
    if rows[0]["status"] != "done":
        return "not_done"
    database.execute(
        "INSERT INTO feedback (id, user_id, workout_id, felt, note, created_at) VALUES (?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(workout_id) DO UPDATE SET felt = excluded.felt, note = excluded.note",
        (str(uuid.uuid4()), user_id, workout_id, felt, (note or "").strip() or None, now.isoformat()),
    )
    return "saved"


def next_planned_workout(database: Database, user_id: str, today: date) -> dict | None:
    """Her first live planned run after `today`, of her active plan: {date, title, minutes}, or None."""
    rows = read_planned_workouts(database, user_id, (today + timedelta(days=1)).isoformat(), "9999-12-31")
    # Live rows with a plan are the active plan's (a paused plan's aren't live); ad-hoc rows have none.
    row = next((row for row in rows if row["plan_id"]), None)
    if row is None:
        return None
    minutes = planned_minutes(row)
    return {"date": row["scheduled_date"], "title": row["title"],
            "minutes": round(minutes) if minutes is not None else None}


def read_latest_ratings(database: Database, user_id: str, first_day: str, last_day: str, count: int) -> list[str]:
    """The ratings (`felt` only, never the note) of her newest `count` rated done runs scheduled
    `first_day`..`last_day` (one-offs too), newest first."""
    rows = database.execute(
        "SELECT f.felt FROM feedback f JOIN workouts w ON w.id = f.workout_id WHERE f.user_id = ?"
        " AND w.status = 'done' AND w.scheduled_date BETWEEN ? AND ?"
        " ORDER BY w.scheduled_date DESC, w.actual_started_at DESC, w.id DESC LIMIT ?",
        (user_id, first_day, last_day, count),
    )
    return [row["felt"] for row in rows]


def count_hard_ratings(database: Database, user_id: str) -> int:
    """How many of her done runs she has rated hard, ever."""
    rows = database.execute(
        "SELECT COUNT(*) AS n FROM feedback f JOIN workouts w ON w.id = f.workout_id"
        " WHERE f.user_id = ? AND w.status = 'done' AND f.felt = 'hard'",
        (user_id,),
    )
    return rows[0]["n"]


def read_recent_feedback(database: Database, user_id: str, first_day: str, last_day: str) -> list[dict]:
    """Her ratings for done runs scheduled `first_day`..`last_day` (one-offs too), in date order."""
    return database.execute(
        "SELECT w.scheduled_date, w.session_type, w.type, f.felt, f.note FROM feedback f"
        " JOIN workouts w ON w.id = f.workout_id WHERE f.user_id = ? AND w.status = 'done'"
        " AND w.scheduled_date BETWEEN ? AND ? ORDER BY w.scheduled_date",
        (user_id, first_day, last_day),
    )
