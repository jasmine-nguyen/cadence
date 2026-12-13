"""The calendar sync (`backend/calendar_sync.py`): COROS's Cadence entries match the planned runs.

The seam is `sync_calendar`. Only the system boundaries are faked: coros-mcp (the shared
in-memory calendar) and Turso (the `backend_db` fixture runs each test on both back ends).
"""

import json
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

from backend import db
from tests.support.core_rows import (
    new_id, plan_row, seed_user_with_plan, set_heart_rate, user_row, watch_entry_row, workout_row,
)
from tests.support.database import TOKEN
from tests.support.login_claims import login_claims
from tests.support.account_logins import SECRET_WITH_OLD_LOGINS, STORED_COROS, STORED_LOGIN_KEYS, store_logins_from
from tests.support.fake_coros_api import unreadable_secret
from tests.support.fake_coros_api import (
    FakeCorosCalendar,
    easy_run_steps,
    melbourne_day,
    melbourne_today,
    walk_run_steps,
)

CREDS = SECRET_WITH_OLD_LOGINS


def _steps(minutes):
    return json.dumps(easy_run_steps(minutes))


def _coros_names(database, *workout_ids):
    return [
        database.execute("SELECT coros_name FROM workouts WHERE id = ?", (workout_id,))[0]["coros_name"]
        for workout_id in workout_ids
    ]


def test_calendar_gets_the_planned_runs_once_replaced_runs_go_first_and_other_entries_stay(backend_db, monkeypatch):
    database, backend_name, _, _ = backend_db
    today = melbourne_today()
    day1, day3 = melbourne_day(1), melbourne_day(3)

    user_id, plan_id = seed_user_with_plan(database)
    new_run, old_run, replacement = new_id(), new_id(), new_id()
    database.batch([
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
    user_id, plan_id = seed_user_with_plan(database, *workouts)
    coros = FakeCorosCalendar(copies=copies)
    for offset, name, seconds in existing:
        coros.add_existing(offset, name, seconds)
    coros.install(monkeypatch)
    return database, user_id, plan_id, coros


def _synced_run(backend_db, monkeypatch, steps_json, recorded_steps_json=None, rows=None):
    """Tomorrow's 30-min easy run already on the watch, planned with `steps_json` (or `rows`); with
    `recorded_steps_json`, the sync's record says the watch holds those steps. Returns (database, user_id, coros, pair)."""
    pair = (melbourne_day(1), "Cadence · Easy run · 30 min")
    database, user_id, _, coros = _setup(
        backend_db, monkeypatch, rows or [dict(day=pair[0], steps_json=steps_json, coros_name=pair[1])],
        existing=[(1, pair[1], 1800)])
    if recorded_steps_json:
        database.execute(*watch_entry_row(user_id, pair[0], pair[1], recorded_steps_json))
    return database, user_id, coros, pair


def _session_whose_add_fails(monkeypatch, fails=lambda session: True):
    """A COROS session whose `schedule_run` raises a write error whenever `fails(session)`, else adds as usual."""
    from backend.coros_client import CorosSession, CorosWriteError

    session = CorosSession(CREDS)
    schedule_run = session.schedule_run

    def failing_schedule_run(day, name, steps):
        if fails(session):
            raise CorosWriteError("schedule failed")
        schedule_run(day, name, steps)

    monkeypatch.setattr(session, "schedule_run", failing_schedule_run)
    return session


def _new_heart_rate_targets(steps):
    return [{**step, "intensity_low": 110, "intensity_high": 140} for step in steps]


def _same_length_step_swapped(steps):
    return [{**step, "name": "Steady run", "intensity_low": 140, "intensity_high": 150} for step in steps]


def _cut_by_20_seconds(steps):
    return [{**step, "duration_minutes": step["duration_minutes"] - 1 / 3} for step in steps]


# [A1] the card's three cases: heart-rate targets, a step swapped for one of the same length, a cut under 30 s
@pytest.mark.parametrize("change", [_new_heart_rate_targets, _same_length_step_swapped, _cut_by_20_seconds])
def test_a_run_whose_steps_change_under_the_same_name_is_replaced_on_the_watch_at_the_next_sync(
    backend_db, monkeypatch, change
):
    old_steps = easy_run_steps(30)
    new_steps = change(old_steps)
    database, user_id, plan_id, coros = _setup(
        backend_db, monkeypatch, [dict(day=melbourne_day(1), steps_json=json.dumps(old_steps), planned_duration_s=1800)]
    )
    from backend.calendar_sync import sync_calendar

    sync_calendar(database, CREDS, user_id, melbourne_today())
    assert coros.names() == ["Cadence · Easy run · 30 min"]
    (old_row,) = database.execute("SELECT id FROM workouts WHERE user_id = ?", (user_id,))

    # A plan change replaces the row (its copy carries no coros_name); the name stays the same.
    database.batch([
        ("UPDATE workouts SET status = 'replaced' WHERE id = ?", (old_row["id"],)),
        workout_row(user_id, plan_id, day=melbourne_day(1), steps_json=json.dumps(new_steps), planned_duration_s=1800),
    ])
    coros.calls.clear()
    coros.add_calls.clear()

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    pair = (melbourne_day(1), "Cadence · Easy run · 30 min")
    assert changes.remove == [pair] and changes.add == [pair], "the watch kept the old steps under the same name"
    assert coros.calls == [("remove", pair[1]), ("add", pair[1])]
    assert [call["steps"] for call in coros.add_calls] == [new_steps]
    assert coros.names() == [pair[1]]

    # Nothing changed since: the next sync writes nothing.
    coros.calls.clear()
    assert sync_calendar(database, CREDS, user_id, melbourne_today()).keep == [pair]
    assert coros.calls == []


def test_an_entry_synced_before_its_steps_were_recorded_is_replaced_once_then_kept(backend_db, monkeypatch):
    # The first sync can't know which steps an older entry holds, so it sends them again once.
    database, user_id, coros, pair = _synced_run(backend_db, monkeypatch, _steps(30))
    from backend.calendar_sync import sync_calendar

    first = sync_calendar(database, CREDS, user_id, melbourne_today())
    assert (first.remove, first.add) == ([pair], [pair])
    assert coros.names() == [pair[1]]

    coros.calls.clear()
    assert sync_calendar(database, CREDS, user_id, melbourne_today()).keep == [pair]
    assert coros.calls == []


def test_a_changed_run_whose_add_fails_after_its_removal_is_added_once_on_the_rerun(backend_db, monkeypatch):
    new_steps = json.dumps(_new_heart_rate_targets(easy_run_steps(30)))
    database, user_id, coros, pair = _synced_run(backend_db, monkeypatch, new_steps, recorded_steps_json=_steps(30))
    from backend.calendar_sync import sync_calendar
    from backend.coros_client import CorosWriteError

    with pytest.raises(CorosWriteError):
        sync_calendar(database, CREDS, user_id, melbourne_today(), coros=_session_whose_add_fails(monkeypatch))
    assert coros.names() == []

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())
    assert (changes.remove, changes.add) == ([], [pair])
    assert coros.names() == [pair[1]]
    assert [call["steps"] for call in coros.add_calls] == [json.loads(new_steps)]


def test_a_plan_change_that_copies_a_run_with_the_same_steps_writes_nothing(backend_db, monkeypatch):
    # Every plan change replaces rows, and the copy has no coros_name: the record is by day and name, so it still matches.
    database, user_id, coros, pair = _synced_run(backend_db, monkeypatch, None, recorded_steps_json=_steps(30), rows=[
        dict(day=melbourne_day(1), steps_json=_steps(30), status="replaced", coros_name="Cadence · Easy run · 30 min"),
        dict(day=melbourne_day(1), steps_json=_steps(30)),
    ])
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    assert (changes.remove, changes.add, changes.keep) == ([], [], [pair])
    assert coros.calls == []


def test_another_persons_record_of_the_same_run_never_keeps_her_unrecorded_entry(backend_db, monkeypatch):
    # [A2] Records are hers alone: someone else's fingerprint for the same day and name says nothing about her watch.
    database, user_id, _, pair = _synced_run(backend_db, monkeypatch, _steps(30))
    other_user = new_id()
    database.batch([user_row(other_user), watch_entry_row(other_user, pair[0], pair[1], _steps(30))])
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    assert (changes.remove, changes.add) == ([pair], [pair])


def test_a_dry_run_reports_a_run_whose_steps_changed_under_the_same_name_and_writes_nothing(backend_db, monkeypatch):
    # [A3]
    new_steps = json.dumps(_new_heart_rate_targets(easy_run_steps(30)))
    database, user_id, coros, pair = _synced_run(backend_db, monkeypatch, new_steps, recorded_steps_json=_steps(30))
    from backend.calendar_sync import sync_calendar
    record = "SELECT steps_hash FROM watch_entries WHERE user_id = ?"
    before = database.execute(record, (user_id,))

    planned = sync_calendar(database, CREDS, user_id, melbourne_today(), dry_run=True)

    assert (planned.remove, planned.add) == ([pair], [pair])
    assert coros.calls == []
    assert database.execute(record, (user_id,)) == before


@pytest.mark.parametrize("actual, changed, remove, add, keep", [
    (["run"], {"run"}, ["run"], ["run"], []),
    (["run", "run"], {"run"}, ["run"], ["run"], []),  # a changed run with copies: removed and added once
    ([], {"run"}, [], ["run"], []),
    (["run"], set(), [], [], ["run"]),
])
def test_plan_calendar_changes_replaces_a_changed_run_once_and_keeps_an_unchanged_one(
    actual, changed, remove, add, keep
):
    # [A4]
    from backend.calendar_sync import plan_calendar_changes

    pair = lambda name: (melbourne_day(1), name)
    changes = plan_calendar_changes({pair("run")}, [pair(name) for name in actual],
                                    changed={pair(name) for name in changed})

    assert (changes.remove, changes.add, changes.keep) == (
        [pair(name) for name in remove], [pair(name) for name in add], [pair(name) for name in keep])


def test_runs_no_longer_wanted_are_removed_and_duplicates_cleaned_to_one(backend_db, monkeypatch):
    database, user_id, plan_id, coros = _setup(
        backend_db,
        monkeypatch,
        [
            dict(day=melbourne_day(1), status="skipped", steps_json=_steps(30), coros_name="Cadence · Easy run · 30 min"),
            dict(day=melbourne_day(2), steps_json=_steps(25)),
            dict(day=melbourne_day(4), steps_json=_steps(40), coros_name="Cadence · Easy run · 40 min"),
        ],
        existing=[
            (1, "Cadence · Easy run · 30 min", 1800),
            (2, "Cadence · Easy run · 25 min", 1500),
            (2, "Cadence · Easy run · 25 min", 1500),
            (4, "Cadence · Easy run · 40 min", 2400),
        ],
    )
    database.execute(*watch_entry_row(user_id, melbourne_day(4), "Cadence · Easy run · 40 min", _steps(40)))
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    assert changes.remove == [(melbourne_day(1), "Cadence · Easy run · 30 min"), (melbourne_day(2), "Cadence · Easy run · 25 min")]
    assert changes.add == [(melbourne_day(2), "Cadence · Easy run · 25 min")]
    assert sorted(coros.names()) == ["Cadence · Easy run · 25 min", "Cadence · Easy run · 40 min"]

    # Pausing the plan with no end date takes its runs off the calendar.
    database.execute("UPDATE plans SET status = 'paused', paused_until = NULL WHERE id = ?", (plan_id,))
    paused = sync_calendar(database, CREDS, user_id, melbourne_today())
    assert sorted(paused.remove) == [(melbourne_day(2), "Cadence · Easy run · 25 min"), (melbourne_day(4), "Cadence · Easy run · 40 min")]
    assert coros.names() == []


def test_a_sync_with_removes_and_adds_signs_in_to_coros_once(backend_db, monkeypatch):
    database, user_id, _, coros = _setup(
        backend_db,
        monkeypatch,
        [dict(day=melbourne_day(3), steps_json=_steps(30)), dict(day=melbourne_day(5), steps_json=_steps(45))],
        existing=[(1, "Cadence · Easy run · 20 min", 1200), (2, "Cadence · Easy run · 25 min", 1500)],
    )
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    assert changes.remove == [(melbourne_day(1), "Cadence · Easy run · 20 min"), (melbourne_day(2), "Cadence · Easy run · 25 min")]
    assert changes.add == [(melbourne_day(3), "Cadence · Easy run · 30 min"), (melbourne_day(5), "Cadence · Easy run · 45 min")]
    assert sorted(coros.names()) == ["Cadence · Easy run · 30 min", "Cadence · Easy run · 45 min"]
    assert len(coros.login_calls) == 1


def test_a_planned_run_without_steps_is_skipped_and_its_existing_entry_kept(backend_db, monkeypatch):
    database, user_id, _, coros = _setup(
        backend_db,
        monkeypatch,
        [
            dict(day=melbourne_day(1), steps_json=None, coros_name="Cadence · Easy run · 30 min"),
            dict(day=melbourne_day(2), steps_json="not json"),
            dict(day=melbourne_day(3), steps_json=_steps(0)),
        ],
        existing=[(1, "Cadence · Easy run · 30 min", 1800)],
    )
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    assert changes.skipped == [melbourne_day(1), melbourne_day(2), melbourne_day(3)]
    assert changes.keep == [(melbourne_day(1), "Cadence · Easy run · 30 min")]
    assert changes.add == [] and changes.remove == []
    assert coros.calls == []


def test_a_failed_add_raises_and_a_rerun_finishes_the_sync(backend_db, monkeypatch):
    database, user_id, _, coros = _setup(backend_db, monkeypatch, [dict(day=melbourne_day(1), steps_json=_steps(30))], copies=2)
    from backend.calendar_sync import sync_calendar
    from backend.coros_client import CorosWriteError

    with pytest.raises(CorosWriteError):
        sync_calendar(database, CREDS, user_id, melbourne_today())

    coros.copies = 1
    sync_calendar(database, CREDS, user_id, melbourne_today())
    assert coros.names() == ["Cadence · Easy run · 30 min"]
    assert sync_calendar(database, CREDS, user_id, melbourne_today()).keep == [(melbourne_day(1), "Cadence · Easy run · 30 min")]


def test_an_added_entry_keeps_its_name_when_a_later_write_in_the_sync_fails(backend_db, monkeypatch):
    # Else the next night can't match her run to tomorrow's entry and saves it missed.
    from backend.calendar_sync import sync_calendar
    from backend.coros_client import CorosWriteError

    database = backend_db[0]
    user_id = _two_runs(database)
    FakeCorosCalendar().install(monkeypatch)
    session = _session_whose_add_fails(  # the second add: the first is already on the calendar
        monkeypatch, lambda session: session.list_cadence_workouts(melbourne_today(), melbourne_today() + timedelta(days=7)))

    with pytest.raises(CorosWriteError):
        sync_calendar(database, CREDS, user_id, melbourne_today(), coros=session)

    names = {row["scheduled_date"]: row["coros_name"]
             for row in database.execute("SELECT scheduled_date, coros_name FROM workouts")}
    assert names == {melbourne_day(1): "Cadence · Easy run · 30 min", melbourne_day(2): None}


def test_cli_failure_exits_1_without_showing_the_error_text(monkeypatch, capsys, fake_turso):
    url, _ = fake_turso(TOKEN)
    secrets = dict(CREDS, TURSO_DATABASE_URL=url, TURSO_AUTH_TOKEN=TOKEN)
    database = db.connect(secrets)
    db.apply_migrations(database)
    database.batch([user_row(new_id())])
    store_logins_from(database, CREDS)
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


def _cadence(minutes, title="Easy run"):
    return f"Cadence · {title} · {minutes} min"


def test_a_cadence_strength_entry_left_on_the_calendar_from_before_the_gm2_is_removed_and_hers_stays(
    backend_db, monkeypatch
):
    # Strength now goes to the GM2, so an old `Cadence · ` strength entry in the window is no longer wanted.
    database, user_id, _, coros = _setup(backend_db, monkeypatch, [dict(day=melbourne_day(2), steps_json=_steps(30))])
    coros.add_existing(3, "Cadence · Legs", 2400, sport_type=4)  # 4: COROS's strength sport type
    coros.add_existing(3, "Legs", 2400, sport_type=4)  # her own strength entry
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    assert changes.remove == [(melbourne_day(3), "Cadence · Legs")]
    assert changes.add == [(melbourne_day(2), "Cadence · Easy run · 30 min")]
    assert sorted(coros.names()) == ["Cadence · Easy run · 30 min", "Legs"]


def test_only_tomorrow_to_tomorrow_plus_6_is_synced_and_todays_entry_is_left_alone(backend_db, monkeypatch):
    # [A1]
    database, user_id, _, coros = _setup(
        backend_db,
        monkeypatch,
        [dict(day=melbourne_day(offset), steps_json=_steps(30)) for offset in (0, 1, 7, 8)],
        existing=[(0, _cadence(20, "Today"), 1200), (8, _cadence(20, "Far"), 1200)],
    )
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    assert changes.add == [(melbourne_day(1), _cadence(30)), (melbourne_day(7), _cadence(30))]
    assert changes.remove == []
    assert sorted(coros.names()) == sorted([_cadence(20, "Today"), _cadence(20, "Far"), _cadence(30), _cadence(30)])


def test_only_this_users_runs_of_a_live_plan_or_ad_hoc_are_wanted(backend_db, monkeypatch):
    # [A2] [A3]
    database = backend_db[0]
    user_id, paused = seed_user_with_plan(database, status="paused", paused_until=melbourne_day(3))
    other_user, other_plan = seed_user_with_plan(database)
    finished, replaced = new_id(), new_id()
    database.batch([
        plan_row(finished, user_id, status="finished"),
        plan_row(replaced, user_id, status="replaced"),
        workout_row(user_id, paused, day=melbourne_day(2), steps_json=_steps(30), coros_name=_cadence(30, "Paused")),
        workout_row(user_id, paused, day=melbourne_day(3), title="On resume day", steps_json=_steps(30)),
        workout_row(user_id, paused, day=melbourne_day(4), steps_json=_steps(30)),
        workout_row(user_id, None, day=melbourne_day(4), title="Shakeout", steps_json=_steps(15)),
        workout_row(user_id, finished, day=melbourne_day(5), steps_json=_steps(30), coros_name=_cadence(30, "Finished")),
        workout_row(user_id, replaced, day=melbourne_day(6), steps_json=_steps(30), coros_name=_cadence(30, "Old plan")),
        workout_row(other_user, other_plan, day=melbourne_day(1), title="Not Jas", steps_json=_steps(30)),
    ])
    coros = FakeCorosCalendar()
    coros.add_existing(2, _cadence(30, "Paused"), 1800)
    coros.add_existing(5, _cadence(30, "Finished"), 1800)
    coros.add_existing(6, _cadence(30, "Old plan"), 1800)
    coros.install(monkeypatch)
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    # A paused plan's runs are never wanted, even after its paused_until: only a resume makes them live.
    assert sorted(changes.add) == [(melbourne_day(4), _cadence(15, "Shakeout"))]
    assert sorted(changes.remove) == [
        (melbourne_day(2), _cadence(30, "Paused")),
        (melbourne_day(5), _cadence(30, "Finished")),
        (melbourne_day(6), _cadence(30, "Old plan")),
    ]
    assert sorted(coros.names()) == [_cadence(15, "Shakeout")]


def test_a_skipped_run_with_duplicate_entries_keeps_one_on_the_calendar(backend_db, monkeypatch):
    # [A4] A planned run whose steps are unusable keeps its synced entry; copies must not wipe the day.
    database, user_id, _, coros = _setup(
        backend_db,
        monkeypatch,
        [dict(day=melbourne_day(1), steps_json=None, coros_name=_cadence(30))],
        existing=[(1, _cadence(30), 1800), (1, _cadence(30), 1800)],
    )
    from backend.calendar_sync import sync_calendar

    sync_calendar(database, CREDS, user_id, melbourne_today())

    assert _cadence(30) in coros.names()


def _install_cli(monkeypatch, database, argv):
    from backend import calendar_sync

    monkeypatch.setattr(calendar_sync, "connect", lambda secrets: database)
    monkeypatch.setattr(calendar_sync, "get_secrets", lambda: dict(CREDS))
    store_logins_from(database, STORED_LOGIN_KEYS)  # not the secret's old login, so a test can tell them apart
    monkeypatch.setattr(sys, "argv", ["calendar_sync", *argv])
    return calendar_sync


def test_cli_dry_run_prints_the_back_end_then_each_change_and_writes_nothing(backend_db, monkeypatch, capsys):
    # [A5]
    database, user_id, _, coros = _setup(
        backend_db,
        monkeypatch,
        [dict(day=melbourne_day(1), steps_json=_steps(30), workout_id="run-1")],
        existing=[(2, _cadence(20, "Stale"), 1200)],
    )
    calendar_sync = _install_cli(monkeypatch, database, ["--dry-run"])

    calendar_sync.main()

    assert capsys.readouterr().out.splitlines() == [
        f"database: {backend_db[1]}",
        f"would remove {melbourne_day(2)} {_cadence(20, 'Stale')}",
        f"would add {melbourne_day(1)} {_cadence(30)}",
    ]
    assert coros.calls == []
    assert _coros_names(database, "run-1") == [None]


def test_cli_user_id_syncs_only_that_users_runs(backend_db, monkeypatch, capsys):
    # [A6]
    database, _, _, coros = _setup(backend_db, monkeypatch, [dict(day=melbourne_day(1), steps_json=_steps(30))])
    other_user, other_plan = new_id(), new_id()
    database.batch([
        user_row(other_user),
        plan_row(other_plan, other_user),
        workout_row(other_user, other_plan, day=melbourne_day(2), title="Other", steps_json=_steps(25)),
    ])
    calendar_sync = _install_cli(monkeypatch, database, ["--user-id", other_user])

    calendar_sync.main()

    assert coros.names() == [_cadence(25, "Other")]
    # [A6] signed in with that person's stored login, never the secret's
    assert {(c["email"], c["region"]) for c in coros.login_calls} == {(STORED_COROS["email"], STORED_COROS["region"])}


@pytest.mark.parametrize(
    "extra_users, copies, message",
    [
        (-1, 1, "error: expected exactly one user; pass --user-id"),  # no users
        (1, 1, "error: expected exactly one user; pass --user-id"),  # two users
        (0, 2, "error: COROS write failed"),  # COROS made two copies of the add
    ],
)
def test_cli_failures_exit_1_with_a_fixed_message(backend_db, monkeypatch, capsys, extra_users, copies, message):
    # [A7]
    database, user_id, _, coros = _setup(
        backend_db, monkeypatch, [dict(day=melbourne_day(1), steps_json=_steps(30))], copies=copies
    )
    if extra_users < 0:
        database.batch([("DELETE FROM workouts", ()), ("DELETE FROM plans", ()), ("DELETE FROM users", ())])
    database.batch([user_row(new_id()) for _ in range(max(extra_users, 0))])
    calendar_sync = _install_cli(monkeypatch, database, [])

    with pytest.raises(SystemExit) as exit_info:
        calendar_sync.main()

    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == message
    if copies == 1:
        assert coros.login_calls == []  # stopped before reading COROS


def test_cli_without_her_stored_coros_login_stops_before_coros_with_credentials_missing(backend_db, monkeypatch, capsys):
    # e.g. a local database by mistake (no Turso keys): it has no stored login, so nothing on the watch changes.
    database, _, _, coros = _setup(backend_db, monkeypatch, [dict(day=melbourne_day(1), steps_json=_steps(30))])
    calendar_sync = _install_cli(monkeypatch, database, [])
    database.batch([("DELETE FROM account_logins", ())])

    with pytest.raises(SystemExit) as exit_info:
        calendar_sync.main()

    assert (exit_info.value.code, capsys.readouterr().err.strip()) == (1, "error: COROS credentials missing")
    assert coros.login_calls == []


def test_cli_unreadable_secret_exits_1_with_a_fixed_message(backend_db, monkeypatch, capsys):
    database, _, _, coros = _setup(backend_db, monkeypatch, [dict(day=melbourne_day(1), steps_json=_steps(30))])
    calendar_sync = _install_cli(monkeypatch, database, [])

    monkeypatch.setattr(calendar_sync, "get_secrets", unreadable_secret)

    with pytest.raises(SystemExit) as exit_info:
        calendar_sync.main()

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == "error: could not read secret"
    assert CREDS["COROS_PASSWORD"] not in out + err
    assert coros.login_calls == []


def test_a_walk_run_with_repeated_intervals_is_added_with_its_total_minutes(backend_db, monkeypatch):
    database, user_id, _, coros = _setup(
        backend_db,
        monkeypatch,
        [
            dict(day=melbourne_day(1), title="Walk-run", steps_json=json.dumps(walk_run_steps(6))),
            dict(day=melbourne_day(2), title="Walk-run", steps_json=json.dumps(walk_run_steps(0))),
        ],
    )
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    # 5 + 6 × (1 + 2) + 5 = 28 minutes. Zero repeats leaves only the walks, still a usable run.
    assert sorted(changes.add) == [(melbourne_day(1), "Cadence · Walk-run · 28 min"), (melbourne_day(2), "Cadence · Walk-run · 10 min")]
    # The repeat group reaches COROS as written, so the watch shows the intervals.
    assert [call["steps"] for call in coros.add_calls if call["name"].endswith("28 min")] == [walk_run_steps(6)]
    assert sync_calendar(database, CREDS, user_id, melbourne_today()).add == []


def test_a_run_of_part_minutes_goes_on_the_watch_in_whole_minutes_and_a_synced_name_stays(backend_db, monkeypatch):
    # 30.75 min of steps reads "31 min", as the app shows it; an entry synced before under its part-minute name keeps
    # that saved name, so nothing on the watch is removed and added again.
    database, user_id, _, coros = _setup(
        backend_db, monkeypatch,
        [dict(day=melbourne_day(1), steps_json=_steps(30.75)),
         dict(day=melbourne_day(2), steps_json=_steps(30.75), coros_name="Cadence · Easy run · 30.75 min")],
        existing=[(2, "Cadence · Easy run · 30.75 min", 1845)])
    database.execute(*watch_entry_row(user_id, melbourne_day(2), "Cadence · Easy run · 30.75 min", _steps(30.75)))
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    assert (changes.add, changes.remove) == ([(melbourne_day(1), "Cadence · Easy run · 31 min")], [])


@pytest.mark.parametrize("steps", [
    [{"repeat": 3, "steps": []}],
    [{"repeat": 0, "steps": [{"name": "Run", "duration_minutes": 1}]}],
    [{"repeat": 2}],
    [{"repeat": "six", "steps": [{"name": "Run", "duration_minutes": 1}]}],
])
def test_a_run_whose_repeats_add_up_to_nothing_or_are_malformed_is_skipped(backend_db, monkeypatch, steps):
    database, user_id, _, coros = _setup(backend_db, monkeypatch, [dict(day=melbourne_day(1), steps_json=json.dumps(steps))])
    from backend.calendar_sync import sync_calendar

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    assert changes.add == [] and coros.add_calls == []


def _jas_through_the_app_server(backend_db, monkeypatch, heart_rate=True):
    """Jas logged in to the app's server (profile made by GET /me, her heart-rate values saved unless `heart_rate`
    is False) and a fake COROS calendar: (database, user_id, coros, app), where app(method, path, body) calls the
    server as her."""
    from backend.app_api import handle_request

    email = "jas@example.test"
    claims = login_claims(new_id(), email)
    database = backend_db[0]
    db.apply_migrations(database)

    def app(method, path, body=None):
        return handle_request(database, method, path, claims, body, frozenset({email}))

    assert app("GET", "/me").status == 200
    if heart_rate:
        set_heart_rate(database, claims["sub"])
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    return database, claims["sub"], coros, app


def test_a_run_she_adds_in_the_app_goes_on_the_watch_beside_that_days_plan_run_and_leaves_it_once_skipped(
    backend_db, monkeypatch
):
    # The run is added and skipped through the app's server (its real clock: day 3 is always addable).
    # The plan's own "Easy run · 30 min" the same day keeps its separate entry.
    from backend.calendar_sync import sync_calendar

    database, user_id, coros, app = _jas_through_the_app_server(backend_db, monkeypatch)
    plan_id, added_id = new_id(), new_id()
    database.batch([
        plan_row(plan_id, user_id),
        workout_row(user_id, plan_id, day=melbourne_day(3), steps_json=_steps(30), planned_duration_s=1800),
    ])

    assert app("POST", "/workouts", {"id": added_id, "date": melbourne_day(3), "minutes": 30}).status == 200

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())
    assert sorted(changes.add) == [(melbourne_day(3), _cadence(30, "Added run")), (melbourne_day(3), _cadence(30))]
    assert sorted(coros.names()) == [_cadence(30, "Added run"), _cadence(30)]
    assert _coros_names(database, added_id) == [_cadence(30, "Added run")]

    assert app("POST", f"/workouts/{added_id}/skip", {"reason": "too-busy"}).status == 200

    after_skip = sync_calendar(database, CREDS, user_id, melbourne_today())
    assert after_skip.remove == [(melbourne_day(3), _cadence(30, "Added run"))]
    assert coros.names() == [_cadence(30)]


@pytest.mark.parametrize("units, five_km_name, two_miles_name", [
    ("km", "Cadence · Added run · 5 km", "Cadence · Added run · 3.22 km"),
    ("mi", "Cadence · Added run · 3.11 mi", "Cadence · Added run · 2 mi"),
])
def test_a_run_she_adds_by_distance_goes_on_the_watch_as_an_easy_distance_run_named_in_her_units(
    backend_db, monkeypatch, units, five_km_name, two_miles_name
):
    # Added through the app's server (its real clock: days 2 and 3 are always addable). 3.22 km is 2 mi, sent as km
    # by the app. A second sync writes nothing.
    from backend.calendar_sync import sync_calendar

    database, user_id, coros, app = _jas_through_the_app_server(backend_db, monkeypatch)
    assert app("PATCH", "/me", {"units": units}).status == 200
    five_km, from_miles = new_id(), new_id()
    for run_id, day, km in ((five_km, melbourne_day(2), 5.0), (from_miles, melbourne_day(3), 3.22)):
        assert app("POST", "/workouts", {"id": run_id, "date": day, "distanceKm": km}).status == 200

    changes = sync_calendar(database, CREDS, user_id, melbourne_today())

    expected = [(melbourne_day(2), five_km_name), (melbourne_day(3), two_miles_name)]
    assert sorted(changes.add) == expected
    steps_by_name = {call["name"]: call["steps"] for call in coros.add_calls}
    assert sorted(steps_by_name) == sorted(name for _, name in expected)
    assert steps_by_name[five_km_name] == [
        {"name": "Easy run", "duration_meters": 5000, "intensity_low": 100, "intensity_high": 135}]
    assert {call["intensity_type"] for call in coros.add_calls} == {2}  # a heart-rate run
    assert _coros_names(database, five_km, from_miles) == [name for _, name in expected]
    assert sync_calendar(database, CREDS, user_id, melbourne_today()).add == []


def test_a_run_added_by_someone_without_heart_rate_values_goes_on_the_watch_with_no_heart_rate_target(
    backend_db, monkeypatch
):
    # No LTHR or max HR saved for her: the watch gets time- or distance-only steps, never someone else's bands.
    from backend.calendar_sync import sync_calendar

    database, user_id, coros, app = _jas_through_the_app_server(backend_db, monkeypatch, heart_rate=False)
    assert app("POST", "/workouts", {"id": new_id(), "date": melbourne_day(2), "minutes": 30}).status == 200
    assert app("POST", "/workouts", {"id": new_id(), "date": melbourne_day(3), "distanceKm": 5.0}).status == 200

    sync_calendar(database, CREDS, user_id, melbourne_today())

    assert sorted((str(call["happen_day"]), call["intensity_type"], json.dumps(call["steps"]))
                  for call in coros.add_calls) == [
        (melbourne_day(2).replace("-", ""), 0, json.dumps([{"name": "Easy run", "duration_minutes": 30.0}])),
        (melbourne_day(3).replace("-", ""), 0, json.dumps([{"name": "Easy run", "duration_meters": 5000}]))]


def test_a_distance_run_already_on_the_watch_keeps_its_entry_when_she_switches_units(backend_db, monkeypatch):
    # [A4] Its watch name is in the units she had when it was first synced; switching to miles later doesn't
    # remove and re-add it under a new name.
    from backend.calendar_sync import sync_calendar

    database, user_id, coros, app = _jas_through_the_app_server(backend_db, monkeypatch)
    run_id = new_id()
    assert app("POST", "/workouts", {"id": run_id, "date": melbourne_day(3), "distanceKm": 5.0}).status == 200
    assert sync_calendar(database, CREDS, user_id, melbourne_today()).add == [
        (melbourne_day(3), "Cadence · Added run · 5 km")]

    assert app("PATCH", "/me", {"units": "mi"}).status == 200
    again = sync_calendar(database, CREDS, user_id, melbourne_today())

    assert (again.add, again.remove) == ([], [])
    assert coros.names() == ["Cadence · Added run · 5 km"]


def _coros_synced_at(database, user_id):
    return database.execute("SELECT coros_synced_at FROM users WHERE id = ?", (user_id,))[0]["coros_synced_at"]


@pytest.mark.parametrize(
    "outcome, workouts, existing, copies",
    [
        ("adds a run", [dict(day=melbourne_day(1), steps_json=_steps(30))], (), 1),
        ("nothing to change", [dict(day=melbourne_day(1), steps_json=_steps(30), coros_name="Cadence · Easy run · 30 min")],
         [(1, "Cadence · Easy run · 30 min", 1800)], 1),
        ("dry run", [dict(day=melbourne_day(1), steps_json=_steps(30))], (), 1),
        ("COROS write fails", [dict(day=melbourne_day(1), steps_json=_steps(30))], (), 2),
    ],
)
def test_only_a_finished_real_sync_saves_the_sync_time_on_her_profile(backend_db, monkeypatch, outcome, workouts, existing, copies):
    from datetime import datetime, timezone

    from backend.calendar_sync import sync_calendar
    from backend.coros_client import CorosWriteError

    database, user_id, _, _ = _setup(backend_db, monkeypatch, workouts, existing=existing, copies=copies)
    other_user = new_id()
    database.batch([user_row(other_user)])
    now = datetime(2026, 11, 29, 11, 4, tzinfo=timezone.utc)

    if outcome == "COROS write fails":
        with pytest.raises(CorosWriteError):
            sync_calendar(database, CREDS, user_id, melbourne_today(), now=now)
    else:
        sync_calendar(database, CREDS, user_id, melbourne_today(), dry_run=outcome == "dry run", now=now)

    stamped = outcome in ("adds a run", "nothing to change")
    assert _coros_synced_at(database, user_id) == (now.isoformat() if stamped else None)
    assert _coros_synced_at(database, other_user) is None


def test_a_sync_waits_for_another_one_of_hers_to_finish_so_a_run_is_added_once(backend_db, monkeypatch):
    # The nightly check and a check-in's re-plan both sync at 22:00: the second reads the calendar the first left.
    from backend import calendar_sync

    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    database.batch([workout_row(user_id, plan_id, day=melbourne_day(1), steps_json=_steps(30),
                                planned_duration_s=1800)])
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    database.execute("INSERT INTO calendar_sync_locks (user_id, token, locked_at) VALUES (?, 'the-other-sync', ?)",
                     (user_id, datetime.now(timezone.utc).isoformat(timespec="seconds")))

    waited = []

    def the_other_sync_finishes(seconds):
        # It added the run, then let go of the lock.
        waited.append(seconds)
        calendar_sync._sync(database, CREDS, user_id, melbourne_today(), False, None, None)
        database.execute("DELETE FROM calendar_sync_locks WHERE token = 'the-other-sync'")

    monkeypatch.setattr(calendar_sync.time, "sleep", the_other_sync_finishes)

    calendar_sync.sync_calendar(database, CREDS, user_id, melbourne_today())

    assert len(waited) == 1
    assert coros.names() == ["Cadence · Easy run · 30 min"]
    assert database.execute("SELECT user_id FROM calendar_sync_locks") == []


def test_a_sync_takes_over_the_lock_of_one_that_stopped(backend_db, monkeypatch):
    from backend import calendar_sync

    database = backend_db[0]
    user_id, _ = seed_user_with_plan(database)
    FakeCorosCalendar().install(monkeypatch)
    stopped_at = datetime.now(timezone.utc) - calendar_sync.LOCK_STALE_AFTER - timedelta(minutes=1)
    database.execute("INSERT INTO calendar_sync_locks (user_id, token, locked_at) VALUES (?, 'stopped', ?)",
                     (user_id, stopped_at.isoformat(timespec="seconds")))

    def never_waits(seconds):
        raise AssertionError("a stopped sync's lock must not make her wait")

    monkeypatch.setattr(calendar_sync.time, "sleep", never_waits)

    calendar_sync.sync_calendar(database, CREDS, user_id, melbourne_today())

    assert database.execute("SELECT user_id FROM calendar_sync_locks") == []


def _slow_session(monkeypatch, database, user_id, during_write):
    """A COROS session on the fake calendar whose every add calls `during_write()` first, then takes longer than
    LOCK_STALE_AFTER (its lock is aged past it)."""
    from backend import calendar_sync
    from backend.coros_client import CorosSession

    FakeCorosCalendar().install(monkeypatch)
    session = CorosSession(CREDS)
    stale = datetime.now(timezone.utc) - calendar_sync.LOCK_STALE_AFTER - timedelta(minutes=1)
    schedule_run = session.schedule_run

    def slow_schedule_run(day, name, steps):
        during_write()
        schedule_run(day, name, steps)
        database.execute("UPDATE calendar_sync_locks SET locked_at = ? WHERE user_id = ?",
                         (stale.isoformat(timespec="seconds"), user_id))

    monkeypatch.setattr(session, "schedule_run", slow_schedule_run)
    return session


def _two_runs(database):
    user_id, plan_id = seed_user_with_plan(database)
    database.batch([workout_row(user_id, plan_id, day=melbourne_day(offset), steps_json=_steps(30),
                                planned_duration_s=1800) for offset in (1, 2)])
    return user_id


def test_a_slow_sync_keeps_its_lock_so_another_sync_waits_instead_of_adding_runs_twice(backend_db, monkeypatch):
    # Each add takes longer than LOCK_STALE_AFTER; before every add another sync still finds the lock held.
    from backend import calendar_sync

    database = backend_db[0]
    user_id = _two_runs(database)
    monkeypatch.setattr(calendar_sync, "_LOCK_WAIT", timedelta(seconds=-1))  # the other sync gives up at once
    attempts = []

    def another_sync_tries():
        with pytest.raises(RuntimeError, match="still running"):
            with calendar_sync._sync_lock(database, user_id):
                pass
        attempts.append(True)

    session = _slow_session(monkeypatch, database, user_id, another_sync_tries)

    changes = calendar_sync.sync_calendar(database, CREDS, user_id, melbourne_today(), coros=session)

    assert (len(changes.add), len(attempts)) == (2, 2)
    assert database.execute("SELECT user_id FROM calendar_sync_locks") == []


def test_a_sync_whose_lock_was_taken_over_stops_writing(backend_db, monkeypatch):
    # The first add took so long that another sync took the lock over: the second add is left to that one.
    from backend import calendar_sync

    database = backend_db[0]
    user_id = _two_runs(database)

    def another_sync_takes_over():
        database.execute("DELETE FROM calendar_sync_locks WHERE user_id = ?", (user_id,))
        database.execute("INSERT INTO calendar_sync_locks (user_id, token, locked_at) VALUES (?, 'the-other-sync', ?)",
                         (user_id, datetime.now(timezone.utc).isoformat(timespec="seconds")))

    session = _slow_session(monkeypatch, database, user_id, another_sync_takes_over)

    with pytest.raises(RuntimeError, match="took over"):
        calendar_sync.sync_calendar(database, CREDS, user_id, melbourne_today(), coros=session)

    assert len(session.list_cadence_workouts(melbourne_today(), melbourne_today() + timedelta(days=7))) == 1
    assert [row["token"] for row in database.execute("SELECT token FROM calendar_sync_locks")] == ["the-other-sync"]


def test_plan_dates_cross_month_and_dst_boundaries():
    # tomorrow plus 6, plain calendar days across the 4 Oct DST change and month end
    from backend.calendar_sync import plan_dates

    assert plan_dates(date(2026, 9, 28)) == [
        "2026-09-29", "2026-09-30", "2026-10-01", "2026-10-02", "2026-10-03", "2026-10-04", "2026-10-05"]
