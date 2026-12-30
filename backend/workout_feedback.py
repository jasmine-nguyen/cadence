"""Post-run feedback ("How did it feel?"): saving her rating, note and "Something hurts", and the next run to show after.

No COROS or Claude imports, so the app server's cold start stays light. Notes may hold health
details, and "Something hurts" is one: never log or print them, and keep them out of errors.
"""

import uuid
from datetime import date, datetime, timedelta

from backend.db import Database
from backend.plan_easing import SKIP_EASE_DAYS
from backend.plan_pause import resume_first_day
from backend.planned_workouts import DONE_STATUS, RUNS_TABLE, planned_minutes, read_planned_workouts
from backend.user_time_zone import utc_stamp

FELT_VALUES = ("easy", "just_right", "hard")  # the old three-step ratings older apps still send and read
# The COROS watch's five-step effort scale, lightest to hardest (`workouts.effort_rating`, migration 0039).
EFFORT_RATINGS = ("very_light", "light", "moderate", "hard", "max_effort")
HARD_EFFORT_RATINGS = ("hard", "max_effort")
# `feedback.felt` can't be empty and takes only the old values: each new rating's nearest is written there too,
# until a later card removes the column (migration 0039's triggers use the same two maps).
NEAREST_FELT = {"very_light": "easy", "light": "easy", "moderate": "just_right", "hard": "hard", "max_effort": "hard"}
EFFORT_FROM_FELT = {"easy": "light", "just_right": "moderate", "hard": "hard"}
NOTE_MAX_CHARS = 500

# The nearest old rating of the saved one, in SQL (for a re-save from an older app).
_NEAREST_FELT_SQL = "CASE effort_rating " + " ".join("WHEN ? THEN ?" for _ in NEAREST_FELT) + " END"
_NEAREST_FELT_PARAMS = tuple(value for pair in NEAREST_FELT.items() for value in pair)


def save_feedback(database: Database, user_id: str, workout_id: str, effort_rating: str, note: str | None,
                  now: datetime, hurts: bool | None = None, *, from_old_app: bool = False) -> str:
    """Save (or overwrite) the feedback for one of her done workouts: `effort_rating` on the workout, its nearest old
    rating, the note and "Something hurts" in `feedback`, in one batch.

    Returns "saved", "not_found" (no such workout for this user, or a walk from the watch) or "not_done". A blank note is
    stored as NULL; overwriting keeps the first save's `created_at`. `hurts`: True saves `now` as when she
    said something hurts (again: the later time), False clears it, None leaves it as it was. `from_old_app`: the rating
    came as an old three-step one, so a saved rating with the same nearest old one (Max Effort for "hard") is kept.
    """
    rows = database.execute(f"SELECT status FROM {RUNS_TABLE} WHERE id = ? AND user_id = ?", (workout_id, user_id))
    if not rows:
        return "not_found"
    if rows[0]["status"] != DONE_STATUS:
        return "not_done"
    felt = NEAREST_FELT[effort_rating]
    if from_old_app:
        rating_sql = f"CASE WHEN {_NEAREST_FELT_SQL} = ? THEN effort_rating ELSE ? END"
        rating_params = (*_NEAREST_FELT_PARAMS, felt, effort_rating)
    else:
        rating_sql, rating_params = "?", (effort_rating,)
    database.batch([
        ("INSERT INTO feedback (id, user_id, workout_id, felt, note, created_at, hurts_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
         " ON CONFLICT(workout_id) DO UPDATE SET felt = excluded.felt, note = excluded.note"
         + ("" if hurts is None else ", hurts_at = excluded.hurts_at"),
         (str(uuid.uuid4()), user_id, workout_id, felt, (note or "").strip() or None, now.isoformat(),
          utc_stamp(now) if hurts else None)),
        (f"UPDATE workouts SET effort_rating = {rating_sql} WHERE id = ? AND user_id = ?",
         (*rating_params, workout_id, user_id)),
    ])
    return "saved"


def read_effort_rating(database: Database, user_id: str, workout_id: str) -> str | None:
    """Her five-step rating of one workout, or None when not rated."""
    rows = database.execute("SELECT effort_rating FROM workouts WHERE id = ? AND user_id = ?", (workout_id, user_id))
    return rows[0]["effort_rating"] if rows else None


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
        "SELECT w.scheduled_date, w.session_type, w.type, w.effort_rating, f.note, f.hurts_at FROM feedback f"
        f" JOIN {RUNS_TABLE} w ON w.id = f.workout_id WHERE f.user_id = ? AND w.status = 'completed'"
        " AND w.scheduled_date BETWEEN ? AND ? ORDER BY w.scheduled_date",
        (user_id, first_day, last_day),
    )
