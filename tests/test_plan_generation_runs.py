"""Plan builds started from the app (`backend/plan_generation_runs.py`). Start, step, finish and the reply the app
reads are covered through `POST`/`GET /plan/generate` in tests/test_app_api.py; this file covers the stale rule.
"""

from datetime import datetime, timedelta, timezone

from backend import db, plan_generation_runs
from tests.support.core_rows import new_id, user_row
from tests.support.plan_goals import sample_goal

STARTED = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)


def test_a_build_still_running_after_16_minutes_counts_as_failed_and_no_longer_blocks_a_new_one(backend_db):
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), STARTED)

    within = STARTED + timedelta(minutes=15)
    assert plan_generation_runs.latest_run(database, user_id, within)["status"] == "running"
    assert plan_generation_runs.start_run(database, user_id, sample_goal(), within) is None
    assert plan_generation_runs.run_goal(database, run_id, within) == (user_id, sample_goal())

    past = STARTED + timedelta(minutes=17)
    assert plan_generation_runs.run_goal(database, run_id, past) is None  # the worker asks nothing
    assert plan_generation_runs.latest_run(database, user_id, past) == {
        "id": run_id, "status": "failed", "step": "analysing"}
    second = plan_generation_runs.start_run(database, user_id, sample_goal(), past)
    assert second not in (None, run_id)
    assert plan_generation_runs.latest_run(database, user_id, past)["id"] == second
