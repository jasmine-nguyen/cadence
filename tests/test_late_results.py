"""Yesterday's missed runs that reached COROS after that night's check (`backend/late_results.py`).

Seam: `run_nightly` on two nights in a row, with COROS (the shared in-memory one) and Turso (`backend_db`) the only
boundaries faked. "Yesterday" is the night before Melbourne's today.
"""

import json
from datetime import timedelta

import pytest

from tests.support.account_logins import SECRET_WITH_OLD_LOGINS
from tests.support.core_rows import seed_user_with_plan
from tests.support.fake_coros_api import (
    BENCHMARK_EFFORT_M, BENCHMARK_LAP_DETAIL, BENCHMARK_STEPS_JSON, EASY_30, EASY_45, FakeCorosCalendar, melbourne_day,
    melbourne_today,
)

NAME = "Cadence · Easy run · 30 min"


@pytest.fixture
def two_nights(backend_db, monkeypatch):
    """Her easy run yesterday, on the watch, in a plan week that began yesterday; (database, coros, user_id, night)."""
    from backend import nightly

    monkeypatch.setattr(nightly, "needs_planner", lambda today: False)  # any weekday: never the Sunday coach
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(
        database, dict(EASY_30, day=melbourne_day(-1), workout_id="yesterday", coros_name=NAME),
        dict(EASY_45, day=melbourne_day(3), workout_id="later"), start_date=melbourne_day(-8))
    coros = FakeCorosCalendar()
    coros.add_existing(-1, NAME, 1800)
    coros.install(monkeypatch)

    def night(offset, practice=False):
        return nightly.run_nightly(database, SECRET_WITH_OLD_LOGINS, user_id, melbourne_today() + timedelta(days=offset),
                                   practice=practice, limits_exempt=True)

    return database, coros, user_id, night


def _syncs_late(coros, sport_type=101, minutes=30):
    """Yesterday's run reaches COROS now, linked to its entry."""
    activity = coros.add_activity(-1, sport_type=sport_type, minutes=minutes, distance_km=4.0, hour=16)
    next(e for e in coros.entries if e["name"] == NAME)["activity_id"] = activity
    return activity


def _row(database, workout_id):
    [row] = database.execute("SELECT status, coros_activity_id, actual_duration_seconds FROM workouts WHERE id = ?",
                             (workout_id,))
    return row


def _moved_copy(database):
    """The copy last night's shift put on today."""
    rows = database.execute("SELECT id, status FROM workouts WHERE adjustment_id IS NOT NULL AND scheduled_date = ?",
                            (melbourne_day(0),))
    assert len(rows) == 1
    return rows[0]


def _planned_days(database):
    return [row["scheduled_date"] for row in database.execute(
        "SELECT scheduled_date FROM workouts WHERE status = 'planned' ORDER BY scheduled_date")]


def test_a_run_synced_after_the_check_is_saved_done_the_next_night_and_its_moved_copy_is_dropped(two_nights, capsys):
    database, coros, _, night = two_nights
    night(-1)
    assert (_row(database, "yesterday")["status"], _moved_copy(database)["status"]) == ("missed", "planned")
    activity = _syncs_late(coros)
    capsys.readouterr()

    before = database.execute("SELECT * FROM workouts ORDER BY id")
    night(0, practice=True)
    assert database.execute("SELECT * FROM workouts ORDER BY id") == before
    assert "late result: would save 1 done yesterday, 1 moved copy dropped" in capsys.readouterr().out

    result = night(0)

    assert _row(database, "yesterday") == {
        "status": "completed", "coros_activity_id": activity, "actual_duration_seconds": 1800}
    # Not judged missed tonight, so never moved on to be run a second time.
    assert _moved_copy(database)["status"] == "replaced"
    assert result.comparison.outcomes == []
    assert _planned_days(database) == [melbourne_day(3)]
    assert "late result: saved 1 done yesterday, 1 moved copy dropped" in capsys.readouterr().out


def test_a_copy_she_also_ran_today_keeps_its_own_result(two_nights):
    database, coros, _, night = two_nights
    night(-1)
    _syncs_late(coros)
    today_entry = next(e for e in coros.entries if e["name"] == NAME and not e.get("activity_id"))
    today_entry["activity_id"] = coros.add_activity(0, minutes=30, hour=7)

    night(0)

    assert _row(database, "yesterday")["status"] == "completed"
    assert _moved_copy(database)["status"] == "completed"


@pytest.mark.parametrize("skip_reason, status", [("too-busy", "replaced"), ("injury", "skipped")])
def test_a_copy_she_skipped_today_is_never_made_up_and_a_hold_back_skip_stays_for_the_coach(
    two_nights, skip_reason, status
):
    database, coros, _, night = two_nights
    night(-1)
    _syncs_late(coros)
    copy = _moved_copy(database)["id"]
    database.execute("UPDATE workouts SET status = 'skipped', skip_reason = ? WHERE id = ?", (skip_reason, copy))

    night(0)

    assert _row(database, copy)["status"] == status
    assert _planned_days(database) == [melbourne_day(3)]


def test_a_run_coros_never_got_stays_missed_and_a_failed_recheck_never_fails_the_night(
    two_nights, monkeypatch, capsys
):
    from backend.coros_client import CorosSession

    database, coros, _, night = two_nights
    night(-1)
    coros.add_activity(-1, minutes=30, hour=16)  # not started from the entry: never paired by day or length
    night(0, practice=True)
    assert "late result" not in capsys.readouterr().out

    _syncs_late(coros)
    real = CorosSession.list_activities

    def fails_for_yesterday(self, day):
        if day == melbourne_today() - timedelta(days=1):
            raise RuntimeError("private coros text")
        return real(self, day)

    monkeypatch.setattr(CorosSession, "list_activities", fails_for_yesterday)
    night(0)

    out = capsys.readouterr().out
    assert _row(database, "yesterday")["status"] == "missed"
    assert "late results: not available (RuntimeError)" in out
    assert "private coros text" not in out


def test_an_activity_already_saved_as_a_one_off_keeps_it_and_the_moved_copy_stays(two_nights):
    # COROS had the run at 22:00 but linked it to its entry only later: the one-off keeps the run.
    database, coros, user_id, night = two_nights
    night(-1)
    activity = _syncs_late(coros)
    database.execute(
        "INSERT INTO workouts (id, user_id, scheduled_date, type, title, status, coros_activity_id, created_at)"
        " VALUES ('one-off', ?, ?, 'run', 'Run', 'completed', ?, '2026-01-01')", (user_id, melbourne_day(-1), activity))

    result = night(0)

    assert _row(database, "yesterday")["status"] == "missed"
    assert [o.status for o in result.comparison.outcomes] == ["missed"]


@pytest.mark.parametrize("plan_status", ["paused", "finished"])
def test_a_late_run_of_a_plan_paused_or_finished_since_is_still_saved(two_nights, plan_status):
    database, coros, _, night = two_nights
    night(-1)
    _syncs_late(coros)
    database.execute("UPDATE plans SET status = ?", (plan_status,))

    night(0)

    assert _row(database, "yesterday")["status"] == "completed"
    assert _moved_copy(database)["status"] == "replaced"  # a resume would otherwise bring it back


def test_a_late_benchmark_gets_its_5_minute_distance(two_nights):
    database, coros, _, night = two_nights
    database.execute("UPDATE workouts SET session_type = 'benchmark', steps_json = ? WHERE id = 'yesterday'",
                     (BENCHMARK_STEPS_JSON,))
    night(-1)
    coros.activity_details[_syncs_late(coros)] = BENCHMARK_LAP_DETAIL

    night(0)

    [row] = database.execute("SELECT benchmark_distance_metres AS metres FROM workouts WHERE id = 'yesterday'")
    assert row["metres"] == BENCHMARK_EFFORT_M
