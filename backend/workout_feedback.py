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
# The COROS watch's five-step effort scale, lightest to hardest (`workouts.effort_rating`, migration 0040).
EFFORT_RATINGS = ("very_light", "light", "moderate", "hard", "max_effort")
HARD_EFFORT_RATINGS = ("hard", "max_effort")
# `feedback.felt` can't be empty and takes only the old values: each new rating's nearest is written there too,
# until a later card removes the column (migration 0040's triggers use the same two maps).
NEAREST_FELT = {"very_light": "easy", "light": "easy", "moderate": "just_right", "hard": "hard", "max_effort": "hard"}
EFFORT_FROM_FELT = {"easy": "light", "just_right": "moderate", "hard": "hard"}
NOTE_MAX_CHARS = 500


def rating_from_request(body: dict) -> tuple[str, bool] | None:
    """The five-step rating a save's `body` carries, and whether an older app sent it (as `felt`, one of the old
    three, with no `effortRating`); None when it's missing or not a known rating."""
    effort_rating, felt = body.get("effortRating"), body.get("felt")
    from_old_app = effort_rating is None
    if (from_old_app or felt is not None) and felt not in FELT_VALUES:
        return None
    if from_old_app:
        return EFFORT_FROM_FELT[felt], True
    return (effort_rating, False) if effort_rating in EFFORT_RATINGS else None


def rating_reply(effort_rating: str | None) -> dict:
    """Her rating as replies carry it, with its nearest old one (`felt`) for older apps; empty when not rated."""
    return {"effortRating": effort_rating, "felt": NEAREST_FELT[effort_rating]} if effort_rating else {}


def save_feedback(database: Database, user_id: str, workout_id: str, effort_rating: str, note: str | None,
                  now: datetime, hurts: bool | None = None, *,
                  from_old_app: bool = False) -> tuple[str, str | None]:
    """Save (or overwrite) the feedback for one of her done workouts: `effort_rating` on the workout, its nearest old
    rating, the note and "Something hurts" in `feedback`, in one batch.

    Returns ("saved", the rating now saved), or "not_found" (no such workout for this user, or a walk from the watch)
    or "not_done" with None. A blank note is stored as NULL; overwriting keeps the first save's `created_at`.
    `hurts`: True saves `now` as when she said something hurts (again: the later time), False clears it, None leaves
    it as it was. `from_old_app`: the rating came as an old three-step one, so a saved rating with the same nearest
    old one (Max Effort for "hard") is kept.
    """
    rows = database.execute(
        f"SELECT status, effort_rating FROM {RUNS_TABLE} WHERE id = ? AND user_id = ?", (workout_id, user_id))
    if not rows:
        return "not_found", None
    if rows[0]["status"] != DONE_STATUS:
        return "not_done", None
    felt, before = NEAREST_FELT[effort_rating], rows[0]["effort_rating"]
    if from_old_app and NEAREST_FELT.get(before) == felt:
        effort_rating = before
    database.batch([
        # First, so migration 0040's trigger on `feedback` finds the rating already there and leaves it alone.
        ("UPDATE workouts SET effort_rating = ? WHERE id = ? AND user_id = ?", (effort_rating, workout_id, user_id)),
        ("INSERT INTO feedback (id, user_id, workout_id, felt, note, created_at, hurts_at) VALUES (?, ?, ?, ?, ?, ?, ?)"
         " ON CONFLICT(workout_id) DO UPDATE SET felt = excluded.felt, note = excluded.note"
         + ("" if hurts is None else ", hurts_at = excluded.hurts_at"),
         (str(uuid.uuid4()), user_id, workout_id, felt, (note or "").strip() or None, now.isoformat(),
          utc_stamp(now) if hurts else None)),
    ])
    return "saved", effort_rating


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


def pain_report_statement(user_id: str) -> tuple[str, tuple]:
    """The read behind `read_pain_ease_until`, for a caller batching reads (`pain_ease_until` its one row)."""
    return "SELECT MAX(hurts_at) AS hurts_at FROM feedback WHERE user_id = ?", (user_id,)


def read_pain_ease_until(database: Database, user_id: str) -> date | None:
    """`pain_ease_until` from her saved reports."""
    [row] = database.execute(*pain_report_statement(user_id))
    return pain_ease_until(row["hurts_at"])


def pain_ease_until(hurts_at: str | None) -> date | None:
    """The last day to keep easy after she last said something hurts, or None when no report stands. The days start
    where an app change can first land (`resume_first_day`: from 22:00 Melbourne tonight's check has run, so they
    start a day later) and are as many as after an injury skip. By the report's time, not the run's date, so any
    night inside them eases (a failed night's days are caught up by the next)."""
    if hurts_at is None:
        return None
    return resume_first_day(datetime.fromisoformat(hurts_at)) + timedelta(days=SKIP_EASE_DAYS - 1)


def read_recent_feedback(database: Database, user_id: str, first_day: str, last_day: str) -> list[dict]:
    """Her feedback on done runs scheduled `first_day`..`last_day` (one-offs too), in date order: every run with a
    rating (from the app or the watch) or a feedback row; note and hurts_at None without one."""
    return database.execute(
        "SELECT w.scheduled_date, w.session_type, w.type, w.effort_rating, f.note, f.hurts_at"
        f" FROM {RUNS_TABLE} w LEFT JOIN feedback f ON f.workout_id = w.id WHERE w.user_id = ?"
        " AND w.status = 'completed' AND w.scheduled_date BETWEEN ? AND ?"
        " AND (w.effort_rating IS NOT NULL OR f.workout_id IS NOT NULL) ORDER BY w.scheduled_date",
        (user_id, first_day, last_day),
    )
