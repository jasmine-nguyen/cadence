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
