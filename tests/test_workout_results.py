"""Saving the nightly results on workouts (`backend/workout_results.py`).

Seam: `save_day_results(database, user_id, comparison)` on both back ends (`backend_db`). Done
rows, reruns and done-never-goes-back-to-missed are covered end to end in `tests/test_nightly.py`.
"""

from backend import db
from backend.workout_comparison import DayComparison, WorkoutOutcome
from backend.workout_results import save_day_results
from tests.support.core_rows import new_id, plan_row, user_row, workout_row


def _outcome(workout_id, activity=None):
    status = "completed" if activity else "missed"
    return WorkoutOutcome(workout_id, "Easy run", status, activity and activity["activity_id"], 30, None, activity)


def _activity(activity_id):
    return {"activity_id": activity_id, "duration_s": 1800, "distance_km": 5.0, "avg_hr": 135}


def test_skipped_replaced_and_already_saved_activities_are_left_alone(backend_db):
    # The app may skip or replace a row after the comparison read it; and an activity already on a
    # replaced row (UNIQUE coros_activity_id) mustn't be saved a second time or fail the batch.
    database = backend_db[0]
    db.apply_migrations(database)
    user_id, plan_id = new_id(), new_id()
    database.batch([
        user_row(user_id),
        plan_row(plan_id, user_id),
        workout_row(user_id, plan_id, workout_id="old", status="replaced", coros_activity_id="a1"),
        workout_row(user_id, None, workout_id="new"),
        workout_row(user_id, None, workout_id="skipped", status="skipped"),
        workout_row(user_id, None, workout_id="replaced", status="replaced"),
    ])

    save_day_results(database, user_id, DayComparison(
        [_outcome("new", _activity("a1")), _outcome("skipped", _activity("a2")), _outcome("replaced")], [],
    ))

    rows = database.execute("SELECT id, status, coros_activity_id, actual_duration_s FROM workouts")
    assert {r["id"]: (r["status"], r["coros_activity_id"], r["actual_duration_s"]) for r in rows} == {
        "old": ("replaced", "a1", None),
        "new": ("planned", None, None),
        "skipped": ("skipped", None, None),
        "replaced": ("replaced", None, None),
    }
