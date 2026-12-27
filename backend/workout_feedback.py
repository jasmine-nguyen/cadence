"""Post-run feedback ("How did it feel?"): saving her rating, note and "Something hurts", and the next run to show after.

No COROS or Claude imports, so the app server's cold start stays light. Notes may hold health
details, and "Something hurts" is one: never log or print them, and keep them out of errors.
"""

import uuid
from datetime import date, datetime, timedelta

from backend.db import Database
from backend.plan_easing import SKIP_EASE_DAYS
from backend.plan_pause import resume_first_day
from backend.planned_workouts import planned_minutes, read_planned_workouts, runs_only_sql
from backend.user_time_zone import utc_stamp

FELT_VALUES = ("easy", "just_right", "hard")
NOTE_MAX_CHARS = 500


def save_feedback(database: Database, user_id: str, workout_id: str, felt: str, note: str | None,
                  now: datetime, hurts: bool | None = None) -> str:
    """Save (or overwrite) the feedback for one of her done workouts.

    Returns "saved", "not_found" (no such workout for this user, or a walk from the watch) or "not_done". A blank note is
    stored as NULL; overwriting keeps the first save's `created_at`. `hurts`: True saves `now` as when she
    said something hurts (again: the later time), False clears it, None leaves it as it was.
    """
    rows = database.execute(f"SELECT status FROM workouts WHERE id = ? AND user_id = ? AND {runs_only_sql()}",
                            (workout_id, user_id))
    if not rows:
        return "not_found"
    if rows[0]["status"] != "done":
        return "not_done"
    database.execute(
        "INSERT INTO feedback (id, user_id, workout_id, felt, note, created_at, hurts_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(workout_id) DO UPDATE SET felt = excluded.felt, note = excluded.note"
        + ("" if hurts is None else ", hurts_at = excluded.hurts_at"),
        (str(uuid.uuid4()), user_id, workout_id, felt, (note or "").strip() or None, now.isoformat(),
         utc_stamp(now) if hurts else None),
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


def read_pain_ease_until(database: Database, user_id: str) -> date | None:
    """The last day to keep easy after she last said something hurts, or None when no report stands. The days start
    where an app change can first land (`resume_first_day`: from 22:00 Melbourne tonight's check has run, so they
    start a day later) and are as many as after an injury skip. By the report's time, not the run's date, so any
    night inside them eases (a failed night's days are caught up by the next)."""
    [row] = database.execute("SELECT MAX(hurts_at) AS hurts_at FROM feedback WHERE user_id = ?", (user_id,))
    if row["hurts_at"] is None:
        return None
    return resume_first_day(datetime.fromisoformat(row["hurts_at"])) + timedelta(days=SKIP_EASE_DAYS - 1)


def read_recent_feedback(database: Database, user_id: str, first_day: str, last_day: str) -> list[dict]:
    """Her ratings for done runs scheduled `first_day`..`last_day` (one-offs too), in date order."""
    return database.execute(
        "SELECT w.scheduled_date, w.session_type, w.type, f.felt, f.note, f.hurts_at FROM feedback f"
        " JOIN workouts w ON w.id = f.workout_id WHERE f.user_id = ? AND w.status = 'done'"
        " AND w.scheduled_date BETWEEN ? AND ? ORDER BY w.scheduled_date",
        (user_id, first_day, last_day),
    )
