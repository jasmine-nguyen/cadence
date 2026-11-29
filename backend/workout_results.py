"""Saving the nightly results on today's workouts.

A completed or partial workout is saved `done` with its COROS activity, Melbourne start time and
actual seconds, km and average heart rate (partly done is done with fewer minutes than planned). A missed one is saved
`missed`. Done never goes back to missed, and a row the app skipped or replaced in the meantime
is never touched. Each unplanned run is saved once per activity as a done one-off workout (no
plan, no calendar entry). Saving the same comparison twice writes the same values.
"""

import uuid
from datetime import date, datetime, timezone

from backend.db import Database
from backend.workout_comparison import DayComparison

# The NOT EXISTS guard keeps the UNIQUE coros_activity_id safe when the activity is already saved
# on a row the nightly check doesn't read (skipped or replaced).
_SAVE_DONE_SQL = (
    "UPDATE workouts SET status = 'done', coros_activity_id = ?, actual_duration_s = ?,"
    " actual_distance_km = ?, actual_avg_hr = ?, actual_started_at = COALESCE(?, actual_started_at)"
    " WHERE id = ? AND user_id = ? AND status IN ('planned', 'missed', 'done')"
    " AND NOT EXISTS (SELECT 1 FROM workouts o WHERE o.coros_activity_id = ? AND o.id <> workouts.id)"
)
_SAVE_MISSED_SQL = "UPDATE workouts SET status = 'missed' WHERE id = ? AND user_id = ? AND status = 'planned'"
# No conflict target: any row already holding the UNIQUE coros_activity_id (even skipped or
# replaced) means the run is saved, so the insert is skipped.
_SAVE_UNPLANNED_RUN_SQL = (
    "INSERT INTO workouts (id, user_id, plan_id, scheduled_date, type, title, status, coros_activity_id,"
    " actual_duration_s, actual_distance_km, actual_avg_hr, actual_started_at, created_at)"
    " VALUES (?, ?, NULL, ?, 'run', ?, 'done', ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING"
)


def save_day_results(database: Database, user_id: str, comparison: DayComparison, day: date) -> None:
    """Save each outcome on its workout and each unplanned run on `day`, all in one transaction."""
    statements = []
    for o in comparison.outcomes:
        if o.activity is None:
            statements.append((_SAVE_MISSED_SQL, (o.workout_id, user_id)))
            continue
        activity_id = str(o.activity["activity_id"])
        actuals = (o.activity["duration_s"], o.activity["distance_km"], o.activity["avg_hr"], o.activity["started_at"])
        statements.append((_SAVE_DONE_SQL, (activity_id, *actuals, o.workout_id, user_id, activity_id)))
    created_at = datetime.now(timezone.utc).isoformat()
    for a in comparison.unplanned_runs:
        statements.append((_SAVE_UNPLANNED_RUN_SQL, (
            str(uuid.uuid4()), user_id, day.isoformat(), a["sport_name"], str(a["activity_id"]),
            a["duration_s"], a["distance_km"], a["avg_hr"], a["started_at"], created_at,
        )))
    if statements:
        database.batch(statements)
