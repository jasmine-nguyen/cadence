"""Filling in older runs' start times and splits (`backend/activity_details_backfill.py`).

Seams: `fill_activity_details` (what it writes to `workouts`, and the counts it returns) and the command
`main(argv)`. Only the system boundaries are faked: coros-mcp (the shared in-memory COROS, behind a real
`CorosSession`) and Turso (`backend_db`).
"""

import json
import sys
from datetime import date, datetime, time

import pytest

from backend.coros_client import CorosSession
from tests.support.core_rows import seed_user_with_plan
from tests.support.account_logins import SECRET_WITH_OLD_LOGINS, STORED_COROS, STORED_LOGIN_KEYS, store_logins_from
from tests.support.fake_coros_api import COROS_CREDS
from tests.support.fake_coros_api import MELBOURNE, RUN_LAP_SPLITS, FakeCorosCalendar, melbourne_day

KEPT_START = "2026-01-05T06:00:00+11:00"
KEPT_SPLITS = json.dumps([{"km": 1.0, "seconds": 700}])

CREDS = SECRET_WITH_OLD_LOGINS


def _melbourne_7am(offset):
    return datetime.combine(date.fromisoformat(melbourne_day(offset)), time(7), MELBOURNE).isoformat()


def _saved(database, user_id):
    rows = database.execute(
        "SELECT id, actual_started_at, actual_splits_json FROM workouts WHERE user_id = ?", (user_id,)
    )
    return {
        r["id"]: (r["actual_started_at"], json.loads(r["actual_splits_json"]) if r["actual_splits_json"] else None)
        for r in rows
    }


def test_older_done_runs_get_their_start_time_and_splits_once_and_saved_values_are_kept(
    backend_db, monkeypatch, capsys
):
    database, backend_name, _, _ = backend_db
    from backend.activity_details_backfill import BackfillCounts, fill_activity_details

    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    for offset, activity_id in [(-10, "planned"), (-10, "one-off"), (-9, "no-laps"), (-8, "has-start"),
                                (-7, "complete"), (-7, "skipped"), (-6, "walk"), (-5, "laps-fail")]:
        coros.add_activity(offset, activity_id=activity_id, hour=7)
    coros.activity_details["no-laps"] = {"lapList": []}
    coros.activity_details["laps-fail"] = RuntimeError(f"lap read broke for {CREDS['COROS_PASSWORD']}")

    def done(workout_id, offset, **extra):
        return dict(workout_id=workout_id, day=melbourne_day(offset), status="completed", coros_activity_id=workout_id,
                    **extra)

    user_id, _ = seed_user_with_plan(
        database,
        done("planned", -10),
        done("one-off", -10, plan_id=None),
        done("no-laps", -9),
        done("has-start", -8, actual_started_at=KEPT_START),
        done("complete", -7, actual_started_at=KEPT_START, actual_splits_json=KEPT_SPLITS),
        dict(workout_id="skipped", day=melbourne_day(-7), status="skipped", coros_activity_id="skipped"),
        done("not-on-coros", -6),
        done("walk", -6, plan_id=None, type="walk"),  # a walk from the watch: never read
        done("laps-fail", -5),
        dict(workout_id="planned-later", day=melbourne_day(3)),
    )
    expected = {
        "planned": (_melbourne_7am(-10), RUN_LAP_SPLITS),
        "one-off": (_melbourne_7am(-10), RUN_LAP_SPLITS),
        "no-laps": (_melbourne_7am(-9), None),
        "has-start": (KEPT_START, RUN_LAP_SPLITS),
        "complete": (KEPT_START, json.loads(KEPT_SPLITS)),
        "skipped": (None, None),
        "not-on-coros": (None, None),
        "walk": (None, None),
        "laps-fail": (_melbourne_7am(-5), None),
        "planned-later": (None, None),
    }

    first = fill_activity_details(database, user_id, CorosSession(CREDS))
    assert _saved(database, user_id) == expected, backend_name
    assert first == BackfillCounts(runs_checked=6, start_times_filled=4, splits_filled=3, not_on_coros=1,
                                   no_lap_data=1, split_reads_failed=1)
    assert sorted(a for a, _ in coros.detail_calls) == ["has-start", "laps-fail", "no-laps", "one-off", "planned"]

    # A rerun reads COROS again for what's still empty, but writes nothing new.
    coros.detail_calls.clear()
    second = fill_activity_details(database, user_id, CorosSession(CREDS))
    assert _saved(database, user_id) == expected
    assert second == BackfillCounts(runs_checked=3, start_times_filled=0, splits_filled=0, not_on_coros=1,
                                    no_lap_data=1, split_reads_failed=1)
    assert sorted(a for a, _ in coros.detail_calls) == ["laps-fail", "no-laps"]

    out, err = capsys.readouterr()
    assert "splits: not available for one run" in out
    assert CREDS["COROS_PASSWORD"] not in out + err
    assert "lap read broke" not in out + err


def test_command_dry_run_saves_nothing_and_failures_exit_with_fixed_messages(backend_db, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    from backend import activity_details_backfill

    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    coros.add_activity(-4, activity_id="older-run", hour=7)
    user_id, _ = seed_user_with_plan(database, dict(workout_id="older-run", day=melbourne_day(-4), status="completed",
                                                coros_activity_id="older-run"))
    monkeypatch.setattr(activity_details_backfill, "connect", lambda secrets: database)
    monkeypatch.setattr(activity_details_backfill, "get_secrets", lambda: dict(CREDS))
    store_logins_from(database, STORED_LOGIN_KEYS)  # not the secret's old login, so the test can tell them apart

    def run(*argv):
        activity_details_backfill.main(list(argv))
        return capsys.readouterr()

    # --dry-run prints what it would fill and saves nothing.
    out, _ = run("--dry-run")
    assert any(line.startswith("would fill:") for line in out.splitlines()), out
    assert _saved(database, user_id) == {"older-run": (None, None)}, backend_name
    assert {c["email"] for c in coros.login_calls} == {STORED_COROS["email"]}  # [A6] never the secret's login
    coros.login_calls.clear()

    # Failures exit 1 with a fixed message: no stored COROS login (no sign-in tried), or a failed COROS read.
    def failing_login(*args, **kwargs):
        raise RuntimeError(f"login refused for {CREDS['COROS_EMAIL']} / {CREDS['COROS_PASSWORD']}")

    for broken_login, message in [
        (False, "error: activity_details_backfill: COROS credentials missing"),
        (True, "error: activity_details_backfill: COROS read failed (RuntimeError)"),
    ]:
        if broken_login:
            store_logins_from(database, STORED_LOGIN_KEYS)
            monkeypatch.setattr(sys.modules["coros_mcp.coros_api"], "login", failing_login)
        else:  # the secret still holds the old login: it's never used
            database.execute("DELETE FROM account_logins")
        with pytest.raises(SystemExit) as exit_info:
            run()
        out, err = capsys.readouterr()
        assert exit_info.value.code == 1
        assert err.strip() == message
        assert CREDS["COROS_PASSWORD"] not in out + err
        assert CREDS["COROS_EMAIL"] not in out + err
        if not broken_login:
            assert coros.login_calls == []
    assert _saved(database, user_id) == {"older-run": (None, None)}


def test_command_fills_only_the_chosen_users_runs_and_prints_counts(backend_db, monkeypatch, capsys):
    # [A1] [A2] the real run saves and prints its counts; --user-id picks whose runs, others stay empty.
    database, backend_name, _, _ = backend_db
    from backend import activity_details_backfill

    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    coros.add_activity(-4, activity_id="hers", hour=7)
    coros.add_activity(-4, activity_id="theirs", hour=8)
    user_id, _ = seed_user_with_plan(database, dict(workout_id="hers", day=melbourne_day(-4), status="completed", coros_activity_id="hers"))
    other_id, _ = seed_user_with_plan(database, dict(workout_id="theirs", day=melbourne_day(-4), status="completed",
                                                coros_activity_id="theirs"))
    monkeypatch.setattr(activity_details_backfill, "connect", lambda secrets: database)
    monkeypatch.setattr(activity_details_backfill, "get_secrets", lambda: dict(CREDS))
    store_logins_from(database, COROS_CREDS)

    # Two users and no --user-id: a fixed error, nothing read or saved.
    with pytest.raises(SystemExit):
        activity_details_backfill.main([])
    assert capsys.readouterr().err.strip() == (
        "error: activity_details_backfill: expected exactly one user; pass --user-id"
    )

    counts = ("runs checked 1, start times filled 1, splits filled 1, not on coros 0, no lap data 0,"
              " split reads failed 0")
    activity_details_backfill.main(["--user-id", user_id, "--dry-run"])
    assert f"would fill: {counts}" in capsys.readouterr().out.splitlines()
    activity_details_backfill.main(["--user-id", user_id])
    assert f"filled: {counts}" in capsys.readouterr().out.splitlines()
    assert _saved(database, user_id) == {"hers": (_melbourne_7am(-4), RUN_LAP_SPLITS)}, backend_name
    assert _saved(database, other_id) == {"theirs": (None, None)}


def test_coros_list_failure_keeps_dates_already_saved_and_a_rerun_finishes(backend_db, monkeypatch):
    # [A3] each date is saved as it's read, so a failed COROS list later on doesn't lose earlier work.
    database, backend_name, _, _ = backend_db
    from backend.activity_details_backfill import fill_activity_details

    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    coros.add_activity(-10, activity_id="early", hour=7)
    coros.add_activity(-3, activity_id="late", hour=7)
    user_id, _ = seed_user_with_plan(
        database,
        dict(workout_id="early", day=melbourne_day(-10), status="completed", coros_activity_id="early"),
        dict(workout_id="late", day=melbourne_day(-3), status="completed", coros_activity_id="late"),
    )
    coros_api = sys.modules["coros_mcp.coros_api"]
    real_fetch = coros_api.fetch_activities
    late_ymd = melbourne_day(-3).replace("-", "")

    async def fetch_failing_for_late_day(auth, start_day, end_day, page=1, size=30):
        if start_day <= late_ymd <= end_day:
            raise ConnectionError("COROS went away")
        return await real_fetch(auth, start_day, end_day, page=page, size=size)

    monkeypatch.setattr(coros_api, "fetch_activities", fetch_failing_for_late_day)
    with pytest.raises(ConnectionError):
        fill_activity_details(database, user_id, CorosSession(CREDS))
    assert _saved(database, user_id) == {"early": (_melbourne_7am(-10), RUN_LAP_SPLITS), "late": (None, None)}, \
        backend_name

    monkeypatch.setattr(coros_api, "fetch_activities", real_fetch)
    fill_activity_details(database, user_id, CorosSession(CREDS))
    assert _saved(database, user_id) == {"early": (_melbourne_7am(-10), RUN_LAP_SPLITS),
                                         "late": (_melbourne_7am(-3), RUN_LAP_SPLITS)}
