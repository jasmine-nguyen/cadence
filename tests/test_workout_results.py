"""Saving the nightly results on workouts (`backend/workout_results.py`).

Seam: `save_day_results(database, user_id, comparison, day)` on both back ends (`backend_db`). Done
rows, reruns and done-never-goes-back-to-missed are covered end to end in `tests/test_nightly.py`.
"""

from datetime import date

from backend import db
from backend.workout_comparison import DayComparison, WorkoutOutcome
from backend.workout_results import save_day_results
from tests.support.core_rows import new_id, plan_row, user_row, workout_row


def _outcome(workout_id, activity=None):
    status = "completed" if activity else "missed"
    return WorkoutOutcome(workout_id, "Easy run", status, activity and activity["activity_id"], 30, None, activity)


DAY = date(2026, 11, 20)


def _activity(activity_id, sport_type=100, sport_name="Run"):
    return {"activity_id": activity_id, "duration_s": 1800, "distance_km": 5.0, "avg_hr": 135,
            "started_at": None, "sport_type": sport_type, "sport_name": sport_name}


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
    ), DAY)

    rows = database.execute("SELECT id, status, coros_activity_id, actual_duration_s FROM workouts")
    assert {r["id"]: (r["status"], r["coros_activity_id"], r["actual_duration_s"]) for r in rows} == {
        "old": ("replaced", "a1", None),
        "new": ("planned", None, None),
        "skipped": ("skipped", None, None),
        "replaced": ("replaced", None, None),
    }


def test_unplanned_runs_are_saved_once_as_done_one_off_workouts(backend_db):
    # Runs among the extras become done workouts with no plan; walks aren't saved. An activity
    # already on another row (UNIQUE coros_activity_id) isn't saved again and doesn't fail the batch.
    database = backend_db[0]
    db.apply_migrations(database)
    user_id, plan_id = new_id(), new_id()
    database.batch([
        user_row(user_id),
        plan_row(plan_id, user_id),
        workout_row(user_id, plan_id, workout_id="old", status="replaced", coros_activity_id="a-old"),
        workout_row(user_id, None, workout_id="planned"),
    ])
    comparison = DayComparison([_outcome("planned", _activity("a-planned"))], [
        _activity("a-run"),
        _activity("a-indoor", sport_type=101, sport_name="Indoor run"),
        _activity("a-walk", sport_type=900, sport_name="Walk"),
        _activity("a-old"),
    ])

    save_day_results(database, user_id, comparison, DAY)
    save_day_results(database, user_id, comparison, DAY)  # a rerun saves nothing twice

    rows = database.execute(
        "SELECT plan_id, scheduled_date, type, title, status, coros_name, coros_activity_id,"
        " actual_duration_s, actual_distance_km, actual_avg_hr FROM workouts WHERE id NOT IN ('old', 'planned')"
        " ORDER BY coros_activity_id"
    )
    assert [tuple(r.values()) for r in rows] == [
        (None, "2026-11-20", "run", "Indoor run", "done", None, "a-indoor", 1800, 5.0, 135),
        (None, "2026-11-20", "run", "Run", "done", None, "a-run", 1800, 5.0, 135),
    ]
    statuses = database.execute("SELECT id, status, coros_activity_id FROM workouts WHERE id IN ('old', 'planned')")
    assert {r["id"]: (r["status"], r["coros_activity_id"]) for r in statuses} == {
        "old": ("replaced", "a-old"),
        "planned": ("done", "a-planned"),
    }


def test_splits_are_filled_in_by_a_later_rerun_and_kept_when_a_rerun_cant_read_them(backend_db):
    # Planned and unplanned runs alike: a night without splits saves none, a rerun that reads them
    # fills them in, and a later rerun whose lap read failed (no splits) keeps the saved ones.
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id), workout_row(user_id, None, workout_id="planned")])
    comparison = DayComparison([_outcome("planned", _activity("a-planned"))], [_activity("a-run")])
    saved = {"a-planned": [{"km": 1.0, "seconds": 600}], "a-run": [{"km": 0.5, "seconds": 310}]}

    def splits_by_activity():
        rows = database.execute("SELECT coros_activity_id, actual_splits_json FROM workouts")
        return {r["coros_activity_id"]: r["actual_splits_json"] for r in rows}

    save_day_results(database, user_id, comparison, DAY)
    assert splits_by_activity() == {"a-planned": None, "a-run": None}

    save_day_results(database, user_id, comparison, DAY, splits=saved)
    expected = {"a-planned": '[{"km": 1.0, "seconds": 600}]', "a-run": '[{"km": 0.5, "seconds": 310}]'}
    assert splits_by_activity() == expected

    save_day_results(database, user_id, comparison, DAY, splits={})
    assert splits_by_activity() == expected
