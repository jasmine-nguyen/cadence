"""Saving the nightly results on today's workouts.

A full or partial workout is saved `completed` with its COROS activity, Melbourne start time and
actual seconds, km, average heart rate and per-km splits (partly done is done with fewer minutes than
planned). A rerun that couldn't read a start time or splits keeps the saved ones. A missed one is saved
`missed`. Completed never goes back to missed, and a row the app skipped or replaced in the meantime
is never touched. A walk she added is saved the same way and stays a walk, with no splits. Each unplanned run is saved once per activity as a completed one-off workout (type 'run', no
plan, no calendar entry), and so is each walk or hike from the watch (type 'walk', no splits). Saving the same comparison twice writes the same values.
"""

import json
import uuid
from datetime import date, datetime, timezone

from backend.db import Database
from backend.workout_comparison import DayComparison

# The NOT EXISTS guard keeps the UNIQUE coros_activity_id safe when the activity is already saved
# on a row the nightly check doesn't read (skipped or replaced).
_SAVE_DONE_SQL = (
    "UPDATE workouts SET status = 'completed', coros_activity_id = ?, actual_duration_seconds = ?,"
    " actual_distance_km = ?, actual_avg_hr = ?, actual_started_at = COALESCE(?, actual_started_at),"
    " actual_splits_json = COALESCE(?, actual_splits_json)"
    " WHERE id = ? AND user_id = ? AND status IN ('planned', 'missed', 'completed')"
    " AND NOT EXISTS (SELECT 1 FROM workouts o WHERE o.coros_activity_id = ? AND o.id <> workouts.id)"
)
_SAVE_MISSED_SQL = "UPDATE workouts SET status = 'missed' WHERE id = ? AND user_id = ? AND status = 'planned'"
# No conflict target: any row already holding the UNIQUE coros_activity_id (even skipped or
# replaced) means the activity is saved, so the insert is skipped.
_SAVE_ONE_OFF_SQL = (
    "INSERT INTO workouts (id, user_id, plan_id, scheduled_date, type, title, status, coros_activity_id,"
    " actual_duration_seconds, actual_distance_km, actual_avg_hr, actual_started_at, created_at)"
    " VALUES (?, ?, NULL, ?, ?, ?, 'completed', ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING"
)
# Splits for an unplanned run, on its first save or a rerun after a night that couldn't read them;
# saved splits are never overwritten.
_FILL_UNPLANNED_SPLITS_SQL = (
    "UPDATE workouts SET actual_splits_json = ?"
    " WHERE coros_activity_id = ? AND user_id = ? AND plan_id IS NULL AND actual_splits_json IS NULL"
)


def save_day_results(
    database: Database, user_id: str, comparison: DayComparison, day: date, splits: dict | None = None,
    extra_statements: list[tuple[str, tuple]] | None = None,
) -> None:
    """Save each outcome on its workout and each unplanned run and watch walk on `day`, all in one transaction.

    `splits` maps an activity id to its per-km splits ([{"km", "seconds"}]). An activity without
    them keeps whatever splits were saved before (NULL on a first save). `extra_statements` run last in the same
    transaction.
    """
    splits = splits or {}

    def splits_json(activity_id: str):
        return json.dumps(splits[activity_id]) if splits.get(activity_id) else None

    def save_outcome(o, run_splits: str | None):
        if o.activity is None:
            return _SAVE_MISSED_SQL, (o.workout_id, user_id)
        activity_id = str(o.activity["activity_id"])
        actuals = (o.activity["duration_s"], o.activity["distance_km"], o.activity["avg_hr"], o.activity["started_at"])
        return _SAVE_DONE_SQL, (activity_id, *actuals, run_splits, o.workout_id, user_id, activity_id)

    statements = [save_outcome(o, splits_json(str(o.activity_id))) for o in comparison.outcomes]
    statements += [save_outcome(o, None) for o in comparison.added_walks]  # no splits for walks
    created_at = datetime.now(timezone.utc).isoformat()

    def save_one_off(a, workout_type: str):
        return (_SAVE_ONE_OFF_SQL, (
            str(uuid.uuid4()), user_id, day.isoformat(), workout_type, a["sport_name"],
            str(a["activity_id"]), a["duration_s"], a["distance_km"], a["avg_hr"], a["started_at"], created_at,
        ))

    for a in comparison.unplanned_runs:
        activity_id = str(a["activity_id"])
        statements.append(save_one_off(a, "run"))
        run_splits = splits_json(activity_id)
        if run_splits:
            statements.append((_FILL_UNPLANNED_SPLITS_SQL, (run_splits, activity_id, user_id)))
    statements += [save_one_off(a, "walk") for a in comparison.walks]  # no splits for walks
    statements += extra_statements or []
    if statements:
        database.batch(statements)
