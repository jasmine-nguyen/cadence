"""Plan builds started from the app (`backend/plan_generation_runs.py`). Start, step, finish and the reply the app
reads are covered through `POST`/`GET /plan/generate` in tests/test_app_api.py; this file covers the stale rule.
"""

from datetime import datetime, timedelta, timezone

import pytest

from backend import coach_limits, db, plan_generation_runs
from tests.support.coach_usage import take_places, usage_kinds
from tests.support.core_rows import new_id, new_user, plan_row, user_row
from tests.support.database import CountingDatabase
from tests.support.plan_goals import sample_goal

STARTED = datetime(2026, 11, 30, 9, 0, tzinfo=timezone.utc)


def _sync_pending(database, user_id):
    """`watch_sync_pending_sql` on its own, a minute after STARTED."""
    sql, args = plan_generation_runs.watch_sync_pending_sql(user_id, STARTED + timedelta(minutes=1))
    return bool(database.execute(f"SELECT {sql} AS pending", args)[0]["pending"])


def test_a_build_still_running_after_16_minutes_counts_as_failed_and_no_longer_blocks_a_new_one(backend_db):
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), STARTED, limits_exempt=True)

    within = STARTED + timedelta(minutes=15)
    assert plan_generation_runs.latest_run(database, user_id, within)["status"] == "running"
    assert plan_generation_runs.start_run(database, user_id, sample_goal(), within, limits_exempt=True) is None
    assert plan_generation_runs.claim_run(database, run_id, within) == (user_id, sample_goal())
    assert plan_generation_runs.claim_run(database, run_id, within) is None  # a second delivery asks nothing

    past = STARTED + timedelta(minutes=17)
    assert plan_generation_runs.latest_run(database, user_id, past) == {
        "id": run_id, "status": "failed", "step": "paces"}
    second = plan_generation_runs.start_run(database, user_id, sample_goal(), past, limits_exempt=True)
    assert second not in (None, run_id)
    assert plan_generation_runs.latest_run(database, user_id, past)["id"] == second


def test_each_user_sees_and_blocks_only_her_own_builds(backend_db):
    # Another user's running build neither shows nor blocks.
    database = backend_db[0]
    db.apply_migrations(database)
    jas, other = new_id(), new_id()
    database.batch([user_row(jas), user_row(other)])
    other_run = plan_generation_runs.start_run(database, other, sample_goal(), STARTED, limits_exempt=True)
    assert plan_generation_runs.latest_run(database, jas, STARTED) is None

    run_id = plan_generation_runs.start_run(database, jas, sample_goal(), STARTED, limits_exempt=True)
    assert run_id is not None
    plan_generation_runs.finish_run(database, run_id, "done", STARTED)
    assert plan_generation_runs.latest_run(database, jas, STARTED) == {
        "id": run_id, "status": "done", "step": "analysing"}
    assert plan_generation_runs.latest_run(database, other, STARTED) == {
        "id": other_run, "status": "running", "step": "analysing"}


def test_an_older_build_that_stopped_while_syncing_counts_as_done(backend_db):
    # Its plan was saved before the sync: the nightly check adds the week. A build stopped earlier saved nothing.
    database = backend_db[0]
    db.apply_migrations(database)
    jas, other = new_id(), new_id()
    database.batch([user_row(jas), user_row(other)])
    syncing = plan_generation_runs.start_run(database, jas, sample_goal(), STARTED, limits_exempt=True)
    plan_generation_runs.set_step(database, syncing, "syncing", STARTED)
    scheduling = plan_generation_runs.start_run(database, other, sample_goal(), STARTED, limits_exempt=True)
    plan_generation_runs.set_step(database, scheduling, "scheduling", STARTED)

    past = STARTED + timedelta(minutes=17)
    assert plan_generation_runs.latest_run(database, jas, past) == {
        "id": syncing, "status": "done", "step": "syncing"}
    assert plan_generation_runs.latest_run(database, other, past) == {
        "id": scheduling, "status": "failed", "step": "scheduling"}


def test_a_late_finish_never_overwrites_how_a_build_ended(backend_db):
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), STARTED, limits_exempt=True)
    plan_generation_runs.finish_run(database, run_id, "done", STARTED)

    plan_generation_runs.finish_run(database, run_id, "failed", STARTED)  # e.g. a second delivery of the event

    assert plan_generation_runs.latest_run(database, user_id, STARTED) == {
        "id": run_id, "status": "done", "step": "analysing"}


def test_build_running_counts_only_her_build_within_16_minutes_and_never_marks_a_stopped_one_failed(backend_db):
    database = backend_db[0]
    jas, other = new_user(database), new_user(database)
    run_id = plan_generation_runs.start_run(database, jas, sample_goal(), STARTED, limits_exempt=True)

    assert plan_generation_runs.build_running(database, jas, STARTED + timedelta(minutes=16)) is True
    assert plan_generation_runs.build_running(database, other, STARTED) is False
    assert plan_generation_runs.build_running(database, jas, STARTED + timedelta(minutes=17)) is False
    assert database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,)) == [
        {"status": "running"}]
    assert plan_generation_runs.latest_run(database, jas, STARTED + timedelta(minutes=17))["status"] == "failed"


def test_no_watch_sync_is_pending_while_a_build_runs_or_after_it_failed(backend_db):
    # Pending only after a done build saved a plan (covered end to end in tests/test_plan_generation.py).
    database = backend_db[0]
    jas = new_user(database)
    run_id = plan_generation_runs.start_run(database, jas, sample_goal(), STARTED, limits_exempt=True)

    assert _sync_pending(database, jas) is False
    plan_generation_runs.finish_run(database, run_id, "failed", STARTED)
    assert _sync_pending(database, jas) is False


def test_another_persons_build_still_syncing_never_shows_as_her_pending_sync(backend_db):
    # [A1] Each invited person has her own builds: someone else's sync must not hold her "Sending…" line.
    database = backend_db[0]
    jas = new_user(database)
    other, other_plan = new_id(), new_id()
    database.batch([user_row(other), plan_row(other_plan, other)])
    run_id = plan_generation_runs.start_run(database, other, sample_goal(), STARTED, limits_exempt=True)
    plan_generation_runs.finish_run(database, run_id, "done", STARTED, plan_id=other_plan)

    assert (_sync_pending(database, other), _sync_pending(database, jas)) == (True, False)


def test_a_build_starts_in_two_database_trips_and_a_second_start_is_refused(backend_db):
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    counting = CountingDatabase(database)

    run_id = plan_generation_runs.start_run(counting, user_id, sample_goal(), STARTED, limits_exempt=True)

    assert counting.calls == 2  # ending stopped builds, the insert that returns its id
    assert database.execute("SELECT status FROM plan_generation_runs WHERE id = ?", (run_id,)) == [
        {"status": "running"}]
    assert plan_generation_runs.start_run(database, user_id, sample_goal(), STARTED, limits_exempt=True) is None


def test_a_build_claims_her_place_as_it_starts_and_her_third_in_30_days_is_refused_with_nothing_saved(backend_db):
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id)])
    take_places(database, user_id, ("plan_build",), STARTED)

    run_id = plan_generation_runs.start_run(database, user_id, sample_goal(), STARTED, limits_exempt=False)
    # One already running: refused as before, no second place.
    assert plan_generation_runs.start_run(database, user_id, sample_goal(), STARTED, limits_exempt=False) is None
    assert usage_kinds(database, user_id) == [("plan_build", None), ("plan_build", run_id)]

    plan_generation_runs.finish_run(database, run_id, "failed", STARTED)
    with pytest.raises(coach_limits.LimitReached) as refused:
        plan_generation_runs.start_run(database, user_id, sample_goal(), STARTED, limits_exempt=False)
    assert (refused.value.code, refused.value.available_from) == ("plan_build_limit", "2026-12-29")
    assert database.execute("SELECT id FROM plan_generation_runs") == [{"id": run_id}]
