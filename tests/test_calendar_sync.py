"""The calendar sync (`backend/calendar_sync.py`): COROS's Cadence entries match the planned runs.

The seam is `sync_calendar`. Only the system boundaries are faked: coros-mcp (the shared
in-memory calendar) and Turso (the `backend_db` fixture runs each test on both back ends).
"""

import json
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from backend import db
from tests.support.core_rows import new_id, plan_row, user_row, workout_row
from tests.support.database import TOKEN
from tests.support.fake_coros_api import FakeCorosCalendar

CREDS = {"COROS_EMAIL": "jas.coros@example.com", "COROS_PASSWORD": "c0r0s-Sup3rS3cret!", "COROS_REGION": "us"}


def _steps(minutes):
    return json.dumps([{"name": "Easy run", "duration_minutes": minutes, "intensity_low": 100, "intensity_high": 135}])


def _coros_names(database, *workout_ids):
    return [
        database.execute("SELECT coros_name FROM workouts WHERE id = ?", (workout_id,))[0]["coros_name"]
        for workout_id in workout_ids
    ]


def test_calendar_gets_the_planned_runs_once_replaced_runs_go_first_and_other_entries_stay(backend_db, monkeypatch):
    database, backend_name, _, _ = backend_db
    today = datetime.now(ZoneInfo("Australia/Melbourne")).date()
    day1, day3 = (today + timedelta(days=1)).isoformat(), (today + timedelta(days=3)).isoformat()

    db.apply_migrations(database)
    user_id, plan_id = new_id(), new_id()
    new_run, old_run, replacement = new_id(), new_id(), new_id()
    database.batch([
        user_row(user_id),
        plan_row(plan_id, user_id),
        workout_row(user_id, plan_id, day=day1, workout_id=new_run, steps_json=_steps(30), planned_duration_s=1800),
        # Day 3's 30-min run was synced earlier, then replaced by a 20-min run.
        workout_row(
            user_id, plan_id, day=day3, status="replaced", workout_id=old_run,
            steps_json=_steps(30), planned_duration_s=1800, coros_name="Cadence · Easy run · 30 min",
        ),
        workout_row(user_id, plan_id, day=day3, workout_id=replacement, steps_json=_steps(20), planned_duration_s=1200),
    ])

    coros = FakeCorosCalendar()
    coros.add_existing(3, "Cadence · Easy run · 30 min", 1800)
    coros.add_existing(2, "Runna Easy 5k", 1800)  # Runna's
    coros.add_existing(2, "Long run", 5400)  # Jas's own
    coros.add_existing(10, "Cadence · Old run · 40 min", 2400)  # Cadence's, but outside the 7-day window
    coros.install(monkeypatch)

    from backend.calendar_sync import sync_calendar

    expected_add = [(day1, "Cadence · Easy run · 30 min"), (day3, "Cadence · Easy run · 20 min")]
    expected_remove = [(day3, "Cadence · Easy run · 30 min")]

    # Dry run: reports the changes, writes nothing to COROS or the database.
    planned = sync_calendar(database, CREDS, user_id, today, dry_run=True)
    assert sorted(planned.add) == expected_add, backend_name
    assert planned.remove == expected_remove
    assert coros.add_calls == [] and coros.remove_calls == []
    assert _coros_names(database, new_run, replacement) == [None, None]

    # Real run: the replaced entry is removed before anything is added.
    changes = sync_calendar(database, CREDS, user_id, today)
    assert sorted(changes.add) == expected_add
    assert changes.remove == expected_remove
    assert coros.calls[0] == ("remove", "Cadence · Easy run · 30 min")
    assert sorted(coros.calls[1:]) == [("add", "Cadence · Easy run · 20 min"), ("add", "Cadence · Easy run · 30 min")]
    assert sorted(coros.names()) == sorted([
        "Cadence · Easy run · 30 min",
        "Cadence · Easy run · 20 min",
        "Runna Easy 5k",
        "Long run",
        "Cadence · Old run · 40 min",
    ])
    assert _coros_names(database, new_run, replacement) == [
        "Cadence · Easy run · 30 min",
        "Cadence · Easy run · 20 min",
    ]

    # A second sync right after has nothing to do.
    calls_before = list(coros.calls)
    again = sync_calendar(database, CREDS, user_id, today)
    assert coros.calls == calls_before
    assert again.add == [] and again.remove == []
    assert sorted(again.keep) == expected_add


def _setup(backend_db, monkeypatch, workouts, existing=(), copies=1):
    """Migrate, add one user with an active plan and the given workout rows, install the fake COROS."""
    database = backend_db[0]
    db.apply_migrations(database)
    user_id, plan_id = new_id(), new_id()
    database.batch([user_row(user_id), plan_row(plan_id, user_id)] + [workout_row(user_id, plan_id, **w) for w in workouts])
    coros = FakeCorosCalendar(copies=copies)
    for offset, name, seconds in existing:
        coros.add_existing(offset, name, seconds)
    coros.install(monkeypatch)
    return database, user_id, plan_id, coros


def _day(offset):
    return (datetime.now(ZoneInfo("Australia/Melbourne")).date() + timedelta(days=offset)).isoformat()


def _today():
    return datetime.now(ZoneInfo("Australia/Melbourne")).date()


def test_runs_no_longer_wanted_are_removed_and_duplicates_cleaned_to_one(backend_db, monkeypatch):
    database, user_id, plan_id, coros = _setup(
        backend_db,
        monkeypatch,
        [
            dict(day=_day(1), status="skipped", steps_json=_steps(30), coros_name="Cadence · Easy run · 30 min"),
            dict(day=_day(2), steps_json=_steps(25)),
            dict(day=_day(4), steps_json=_steps(40), coros_name="Cadence · Easy run · 40 min"),
        ],
        existing=[
            (1, "Cadence · Easy run · 30 min", 1800),
            (2, "Cadence · Easy run · 25 min", 1500),
            (2, "Cadence · Easy run · 25 min", 1500),
            (4, "Cadence · Easy run · 40 min", 2400),
        ],
    )
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, _today())

    assert changes.remove == [(_day(1), "Cadence · Easy run · 30 min"), (_day(2), "Cadence · Easy run · 25 min")]
    assert changes.add == [(_day(2), "Cadence · Easy run · 25 min")]
    assert sorted(coros.names()) == ["Cadence · Easy run · 25 min", "Cadence · Easy run · 40 min"]

    # Pausing the plan with no end date takes its runs off the calendar.
    database.execute("UPDATE plans SET status = 'paused', paused_until = NULL WHERE id = ?", (plan_id,))
    paused = sync_calendar(database, CREDS, user_id, _today())
    assert sorted(paused.remove) == [(_day(2), "Cadence · Easy run · 25 min"), (_day(4), "Cadence · Easy run · 40 min")]
    assert coros.names() == []


def test_a_planned_run_without_steps_is_skipped_and_its_existing_entry_kept(backend_db, monkeypatch):
    database, user_id, _, coros = _setup(
        backend_db,
        monkeypatch,
        [
            dict(day=_day(1), steps_json=None, coros_name="Cadence · Easy run · 30 min"),
            dict(day=_day(2), steps_json="not json"),
            dict(day=_day(3), steps_json=_steps(0)),
        ],
        existing=[(1, "Cadence · Easy run · 30 min", 1800)],
    )
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, _today())

    assert changes.skipped == [_day(1), _day(2), _day(3)]
    assert changes.keep == [(_day(1), "Cadence · Easy run · 30 min")]
    assert changes.add == [] and changes.remove == []
    assert coros.calls == []


def test_a_failed_add_raises_and_a_rerun_finishes_the_sync(backend_db, monkeypatch):
    database, user_id, _, coros = _setup(backend_db, monkeypatch, [dict(day=_day(1), steps_json=_steps(30))], copies=2)
    from backend.calendar_sync import sync_calendar
    from backend.coros_client import CorosWriteError

    with pytest.raises(CorosWriteError):
        sync_calendar(database, CREDS, user_id, _today())

    coros.copies = 1
    sync_calendar(database, CREDS, user_id, _today())
    assert coros.names() == ["Cadence · Easy run · 30 min"]
    assert sync_calendar(database, CREDS, user_id, _today()).keep == [(_day(1), "Cadence · Easy run · 30 min")]


def test_cli_failure_exits_1_without_showing_the_error_text(monkeypatch, capsys, fake_turso):
    url, _ = fake_turso(TOKEN)
    secrets = dict(CREDS, TURSO_DATABASE_URL=url, TURSO_AUTH_TOKEN=TOKEN)
    database = db.connect(secrets)
    db.apply_migrations(database)
    database.batch([user_row(new_id())])
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)

    async def failing_login(email, *args, **kwargs):
        raise RuntimeError(f"login refused for {email}")

    monkeypatch.setattr(sys.modules["coros_mcp.coros_api"], "login", failing_login)
    from backend import calendar_sync

    monkeypatch.setattr(calendar_sync, "get_secrets", lambda: dict(secrets))
    monkeypatch.setattr(sys, "argv", ["calendar_sync", "--dry-run"])

    with pytest.raises(SystemExit) as exit_info:
        calendar_sync.main()

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert out.splitlines() == ["database: turso"]
    assert "RuntimeError" in err
    assert CREDS["COROS_EMAIL"] not in out + err and TOKEN not in out + err
