"""Seam: `backend.coach_limits` on the fake Turso (`backend_db`): the places a person who isn't exempt may claim for
paid coach jobs (plan builds; check-ins, pace changes and strength fills), each limit's refusal with the Melbourne day
it lifts, and the shared monthly cap."""

import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from backend import coach_limits, db, plan_cleanup
from tests.support.core_rows import new_id, new_user, plan_row

MELBOURNE = ZoneInfo("Australia/Melbourne")
SAVE_FAILED = (sqlite3.IntegrityError, db.TursoSqlError)


def _melbourne(year, month, day, hour=12, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=MELBOURNE)


def _claim(database, user_id, kind, now, **job):
    usage_id, statement = coach_limits.claim_statement(user_id, kind, now, **job)
    database.batch([statement])
    return usage_id


def _usage_rows(database, user_id):
    return database.execute("SELECT id FROM coach_usage WHERE user_id = ?", (user_id,))


def test_each_limit_lets_its_last_job_through_refuses_the_next_with_the_day_it_lifts_and_never_resets(backend_db):
    database = backend_db[0]

    # The secret's list names who is exempt: any case, stray spaces; empty means nobody, never an error.
    exempt = coach_limits.parse_exempt_emails(" JAS@example.test, ,")
    assert coach_limits.is_exempt("jas@example.test", exempt)
    assert not coach_limits.is_exempt("stranger@example.test", exempt)
    assert coach_limits.parse_exempt_emails("") == frozenset()
    assert not coach_limits.is_exempt("jas@example.test", coach_limits.parse_exempt_emails(None))

    # 2 plan builds in any 30 days, counted by Melbourne day: the first at 23:30 on Tue 1 Dec.
    builder = new_user(database)
    _claim(database, builder, "plan_build", _melbourne(2026, 12, 1, 23, 30))
    assert coach_limits.limit_refusal(database, builder, "plan_build", _melbourne(2026, 12, 2)) is None
    _claim(database, builder, "plan_build", _melbourne(2026, 12, 2))
    refused = {"code": "plan_build_limit", "limit": 2, "windowDays": 30, "availableFrom": "2026-12-31"}
    assert coach_limits.limit_refusal(database, builder, "plan_build", _melbourne(2026, 12, 30, 23, 59)) == refused
    with pytest.raises(SAVE_FAILED):
        _claim(database, builder, "plan_build", _melbourne(2026, 12, 30, 23, 59))
    assert len(_usage_rows(database, builder)) == 2
    # 00:30 on 31 Dec (under 30 x 24 hours later): 1 Dec's build has left the window.
    assert coach_limits.limit_refusal(database, builder, "plan_build", _melbourne(2026, 12, 31, 0, 30)) is None
    _claim(database, builder, "plan_build", _melbourne(2026, 12, 31, 0, 30))
    # Builds don't use up her other coach jobs.
    assert coach_limits.limit_refusal(database, builder, "check_in", _melbourne(2026, 12, 31, 1)) is None

    # 4 other coach jobs in any 30 days, of any mix; they don't use up her builds.
    asker = new_user(database)
    for day, kind in ((3, "check_in"), (5, "pace_change"), (6, "strength_fill"), (7, "check_in")):
        _claim(database, asker, kind, _melbourne(2026, 12, day))
    for kind in ("check_in", "pace_change", "strength_fill"):
        assert coach_limits.limit_refusal(database, asker, kind, _melbourne(2026, 12, 8)) == {
            "code": "coach_job_limit", "limit": 4, "windowDays": 30, "availableFrom": "2027-01-02"}, kind
    with pytest.raises(SAVE_FAILED):
        _claim(database, asker, "strength_fill", _melbourne(2026, 12, 8))
    _claim(database, asker, "plan_build", _melbourne(2026, 12, 8))

    # A build she claimed for (once, however often the claim is repeated) that never started gives its place back.
    starter = new_user(database)
    run_id = new_id()
    database.execute(
        "INSERT INTO plan_generation_runs (id, user_id, status, step, goal_json, created_at, updated_at)"
        " VALUES (?, ?, 'running', 'analysing', '{}', ?, ?)",
        (run_id, starter, "2026-12-10T01:00:00Z", "2026-12-10T01:00:00Z"))
    run_exists = "EXISTS (SELECT 1 FROM plan_generation_runs WHERE id = ?)"
    for _ in range(2):
        _claim(database, starter, "plan_build", _melbourne(2026, 12, 10), usage_id=run_id, when_sql=run_exists,
               when_args=(run_id,))
    assert [row["id"] for row in _usage_rows(database, starter)] == [run_id]
    # No claim without its job row (the job's own insert lost its one-running conflict).
    _claim(database, starter, "plan_build", _melbourne(2026, 12, 10), when_sql=run_exists, when_args=(new_id(),))
    assert len(_usage_rows(database, starter)) == 1
    spare = _claim(database, starter, "plan_build", _melbourne(2026, 12, 10))
    assert coach_limits.limit_refusal(database, starter, "plan_build", _melbourne(2026, 12, 10))["code"] == (
        "plan_build_limit")
    coach_limits.release_claim(database, spare)
    assert coach_limits.limit_refusal(database, starter, "plan_build", _melbourne(2026, 12, 10)) is None

    # Removing the plan a build made never resets her count.
    plan_id = new_id()
    database.execute(*plan_row(plan_id, starter))
    database.execute("UPDATE plan_generation_runs SET plan_id = ?, status = 'done' WHERE id = ?", (plan_id, run_id))
    _claim(database, starter, "plan_build", _melbourne(2026, 12, 11))
    database.batch(plan_cleanup.remove_plan_statements(plan_id))
    assert database.execute("SELECT id FROM plans WHERE id = ?", (plan_id,)) == []
    assert len(_usage_rows(database, starter)) == 2
    assert coach_limits.limit_refusal(database, starter, "plan_build", _melbourne(2026, 12, 12)) == {
        "code": "plan_build_limit", "limit": 2, "windowDays": 30, "availableFrom": "2027-01-09"}

    # 30 coach jobs a Melbourne month for everyone together: 5 people fill January.
    early_builder = new_user(database)
    for day in (25, 26):
        _claim(database, early_builder, "plan_build", _melbourne(2026, 12, day))
    january = [new_user(database) for _ in range(5)]
    for person in january:
        for kind in ("plan_build", "plan_build", "check_in", "pace_change", "strength_fill", "check_in"):
            _claim(database, person, kind, _melbourne(2027, 1, 10))
    newcomer = new_user(database)
    month_full = {"code": "monthly_limit", "availableFrom": "2027-02-01"}
    last_minute = _melbourne(2027, 1, 31, 23, 30)
    for kind in ("plan_build", "check_in", "pace_change", "strength_fill"):
        assert coach_limits.limit_refusal(database, newcomer, kind, last_minute) == month_full, kind
    with pytest.raises(SAVE_FAILED):
        _claim(database, newcomer, "check_in", last_minute)
    assert _usage_rows(database, newcomer) == []
    # Both limits reached: the one that lifts later is the reason given.
    assert coach_limits.limit_refusal(database, january[0], "plan_build", _melbourne(2027, 1, 20)) == {
        "code": "plan_build_limit", "limit": 2, "windowDays": 30, "availableFrom": "2027-02-09"}
    assert coach_limits.limit_refusal(database, early_builder, "plan_build", _melbourne(2027, 1, 20)) == month_full
    # 00:30 on 1 Feb in Melbourne is still 31 Jan in UTC, but a new month: a new 30.
    first_of_february = _melbourne(2027, 2, 1, 0, 30)
    assert coach_limits.limit_refusal(database, newcomer, "check_in", first_of_february) is None
    _claim(database, newcomer, "check_in", first_of_february)


def test_a_failed_save_that_no_limit_caused_is_never_taken_for_a_full_month(backend_db):
    database = backend_db[0]
    new_user(database)
    now = _melbourne(2026, 12, 20)

    # A user the database doesn't know breaks a foreign key: a real failure, not a skipped review.
    with pytest.raises(SAVE_FAILED):
        coach_limits.take_sunday_review(database, new_id(), now.date(), now)
