"""The nightly check (`backend/nightly.py`): today's planned workouts vs today's COROS activities.

Seam: `run_nightly(database, creds, user_id, today)`. Only the system boundaries are faked:
coros-mcp (the shared in-memory COROS) and Turso (`backend_db` runs it on both back ends).
"""

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta

import pytest

from backend import db
from backend.workout_comparison import DayComparison, WorkoutOutcome
from tests.support.core_rows import new_id, plan_row, user_row, workout_row
from tests.support.fake_coros_api import COROS_CREDS as CREDS
from tests.support.fake_coros_api import MELBOURNE, FakeCorosCalendar, easy_run_steps
from tests.support.repo import REPO_ROOT


def test_runs_pair_with_the_workout_coros_linked_and_a_missed_run_asks_the_planner(backend_db, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    # A weekday as "today", so the Sunday rule doesn't apply.
    now = datetime.now(MELBOURNE).date()
    base = -1 if now.weekday() == 6 else 0
    today = now + timedelta(days=base)
    day = today.isoformat()

    db.apply_migrations(database)
    user_id, plan_id = new_id(), new_id()
    easy_run, shakeout = new_id(), new_id()
    database.batch([
        user_row(user_id),
        plan_row(plan_id, user_id),
        workout_row(user_id, plan_id, day=day, workout_id=easy_run, title="Easy run",
                    steps_json=json.dumps(easy_run_steps(30)), planned_duration_s=1800,
                    coros_name="Cadence · Easy run · 30 min"),
        workout_row(user_id, None, day=day, workout_id=shakeout, title="Shakeout",
                    steps_json=json.dumps(easy_run_steps(20)), planned_duration_s=1200,
                    coros_name="Cadence · Shakeout · 20 min"),  # ad-hoc
        workout_row(user_id, plan_id, day=day, status="skipped", title="Skipped run", planned_duration_s=2400),
    ])

    coros = FakeCorosCalendar()
    # 07:00 in Melbourne is the previous day in UTC: it still counts for today.
    morning = coros.add_activity(base, sport_type=100, minutes=31, hour=7, name="Runna Easy 5k")
    # COROS tied the shorter run to the 30-minute plan: the link beats closest length (25/30 is done).
    evening = coros.add_activity(base, sport_type=101, minutes=25, hour=18)  # indoor run
    walk = coros.add_activity(base, sport_type=900, minutes=15, hour=12)  # unplanned walk: listed, no planner
    coros.add_activity(base - 1, sport_type=100, minutes=45, hour=19)  # yesterday's run: not today's
    coros.add_activity(base + 1, sport_type=100, minutes=45, hour=6)  # tomorrow's: not today's
    coros.add_existing(base, "Cadence · Easy run · 30 min", 1800, activity_id=evening)
    coros.add_existing(base, "Cadence · Shakeout · 20 min", 1200, activity_id=morning)
    coros.add_existing(base, "Cadence · Strides · 10 min", 600)  # on the watch, not started
    coros.install(monkeypatch)

    from backend.nightly import run_nightly

    result = run_nightly(database, CREDS, user_id, today)

    out = capsys.readouterr().out
    assert result.needs_planner is False, backend_name
    assert {o.workout_id: (o.status, o.activity_id) for o in result.comparison.outcomes} == {
        easy_run: ("completed", evening),
        shakeout: ("completed", morning),
    }
    assert [a["activity_id"] for a in result.comparison.extras] == [walk]
    assert "run_nightly: everything matches, no planner call" in out
    assert [call["skip_mobile"] for call in coros.login_calls] == [True]  # one sign-in for both reads
    coros.login_calls.clear()

    # Planned strides that COROS never linked to a run: missed, so the planner is needed.
    strides = new_id()
    database.execute(*workout_row(user_id, None, day=day, workout_id=strides, title="Strides",
                                  steps_json=json.dumps(easy_run_steps(10)), planned_duration_s=600,
                                  coros_name="Cadence · Strides · 10 min"))

    result = run_nightly(database, CREDS, user_id, today)

    out = capsys.readouterr().out
    assert result.needs_planner is True
    assert len(coros.login_calls) == 1
    assert {o.workout_id: o.status for o in result.comparison.outcomes} == {
        easy_run: "completed",
        shakeout: "completed",
        strides: "missed",
    }
    assert any(line.startswith("missed Strides") for line in out.splitlines())
    assert "run_nightly: planner needed" in out
    assert "everything matches" not in out


def _weekday_today():
    """Melbourne's today, or yesterday if today is Sunday, so the Sunday rule doesn't apply."""
    now = datetime.now(MELBOURNE).date()
    return now - timedelta(days=1 if now.weekday() == 6 else 0)


def _one_user_with_runs(database, *workouts):
    """Migrate, add one user with an active plan, and insert `workout_row` kwargs for each workout."""
    db.apply_migrations(database)
    user_id, plan_id = new_id(), new_id()
    database.batch(
        [user_row(user_id), plan_row(plan_id, user_id)] + [workout_row(user_id, plan_id, **w) for w in workouts]
    )
    return user_id, plan_id


@pytest.mark.parametrize(
    "paused_until_offset, expected",
    [(0, []), (-1, [("run", "missed")])],
    ids=["paused through today", "resumed today"],
)
def test_a_paused_plans_run_and_a_replaced_row_are_not_missed(backend_db, monkeypatch, paused_until_offset, expected):
    # [A1] Only live planned rows count: a run of a plan paused through today and a replaced row aren't today's plan.
    database = backend_db[0]
    today = _weekday_today()
    day = today.isoformat()
    user_id, plan_id = _one_user_with_runs(
        database,
        dict(day=day, status="replaced", title="Old", planned_duration_s=1800),
        dict(day=day, workout_id="run", planned_duration_s=1800),
    )
    paused_until = (today + timedelta(days=paused_until_offset)).isoformat()
    database.execute("UPDATE plans SET status = 'paused', paused_until = ? WHERE id = ?", (paused_until, plan_id))
    FakeCorosCalendar().install(monkeypatch)
    from backend.nightly import run_nightly

    result = run_nightly(database, CREDS, user_id, today)

    assert [(o.workout_id, o.status) for o in result.comparison.outcomes] == expected


def test_sunday_asks_the_planner_even_when_the_day_went_to_plan(backend_db, monkeypatch, capsys):
    # [A2] run_nightly reads the `today` it's given and applies the Sunday rule to it.
    database = backend_db[0]
    now = datetime.now(MELBOURNE).date()
    offset = (6 - now.weekday()) % 7
    sunday = now + timedelta(days=offset)
    user_id, _ = _one_user_with_runs(
        database, dict(day=sunday.isoformat(), workout_id="sun", steps_json=json.dumps(easy_run_steps(30)),
                       coros_name="Cadence · Easy run · 30 min")
    )
    coros = FakeCorosCalendar()
    run = coros.add_activity(offset, minutes=30)
    coros.add_existing(offset, "Cadence · Easy run · 30 min", 1800, activity_id=run)
    coros.install(monkeypatch)
    from backend.nightly import run_nightly

    result = run_nightly(database, CREDS, user_id, sunday)

    assert [(o.workout_id, o.status, o.activity_id) for o in result.comparison.outcomes] == [("sun", "completed", run)]
    assert result.needs_planner is True
    assert capsys.readouterr().out.splitlines()[-1] == "run_nightly: planner needed"


def _install_cli(monkeypatch, database):
    from backend import nightly

    monkeypatch.setattr(nightly, "connect", lambda secrets: database)
    monkeypatch.setattr(nightly, "get_secrets", lambda: dict(CREDS))
    return nightly


def test_cli_prints_the_back_end_then_each_outcome_for_melbournes_today(backend_db, monkeypatch, capsys):
    # [A3] `python -m backend.nightly`: the only user, Melbourne's today.
    database, backend_name, _, _ = backend_db
    today = datetime.now(MELBOURNE).date()
    _one_user_with_runs(database, dict(day=today.isoformat(), title="Easy run", planned_duration_s=1800,
                                       coros_name="Cadence · Easy run · 30 min"))
    coros = FakeCorosCalendar()
    run = coros.add_activity(0, minutes=31)
    coros.add_existing(0, "Cadence · Easy run · 30 min", 1800, activity_id=run)
    coros.install(monkeypatch)
    nightly = _install_cli(monkeypatch, database)

    nightly.main()

    lines = capsys.readouterr().out.splitlines()
    assert lines[:3] == [
        f"database: {backend_name}",
        "weekly split: 4 run, 0 strength, 3 rest",
        "completed Easy run (30 → 31 min)",
    ]
    sunday = today.weekday() == 6
    assert lines[-1] == ("run_nightly: planner needed" if sunday else "run_nightly: everything matches, no planner call")


@pytest.mark.parametrize("two_users", [False, True], ids=["no users", "two users"])
def test_cli_without_exactly_one_user_exits_1_before_reading_coros(backend_db, monkeypatch, capsys, two_users):
    # [A4]
    database = backend_db[0]
    _one_user_with_runs(database)
    if two_users:
        database.batch([user_row(new_id())])
    else:
        database.batch([("DELETE FROM plans", ()), ("DELETE FROM users", ())])
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    nightly = _install_cli(monkeypatch, database)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main()

    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: run_nightly: expected exactly one user"
    assert coros.login_calls == []


def test_nightly_reads_the_current_plans_weekly_split_and_stops_on_a_week_with_no_rest_day(
    backend_db, monkeypatch, capsys
):
    # The split is stored with the plan (`days_per_week` = run days); a finished plan isn't the current one.
    database = backend_db[0]
    today = _weekday_today()
    user_id, plan_id = _one_user_with_runs(database)
    database.batch([
        ("UPDATE plans SET days_per_week = 3, strength_days_per_week = 2 WHERE id = ?", (plan_id,)),
        plan_row(new_id(), user_id, status="finished"),
    ])
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    from backend.nightly import run_nightly
    from backend.weekly_split import WeeklySplit

    result = run_nightly(database, CREDS, user_id, today)

    assert result.weekly_split == WeeklySplit(run_days=3, strength_days=2)
    assert "weekly split: 3 run, 2 strength, 2 rest" in capsys.readouterr().out.splitlines()

    # No current plan: the run goes on and says so.
    database.execute("UPDATE plans SET status = 'finished' WHERE id = ?", (plan_id,))
    result = run_nightly(database, CREDS, user_id, today)
    assert result.weekly_split is None
    assert "weekly split: no active plan" in capsys.readouterr().out.splitlines()

    # A stored 7-run week (the database allows it) stops `python -m backend.nightly` before COROS is read.
    database.execute(
        "UPDATE plans SET status = 'active', days_per_week = 7, strength_days_per_week = 0 WHERE id = ?", (plan_id,)
    )
    coros.login_calls.clear()
    nightly = _install_cli(monkeypatch, database)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main()

    err = capsys.readouterr().err.strip()
    assert exit_info.value.code == 1
    assert err.startswith("error: run_nightly: weekly split: ")
    assert "rest day" in err
    assert coros.login_calls == []


def test_cli_coros_failure_exits_1_without_showing_the_error_text(backend_db, monkeypatch, capsys):
    # [A5] coros-mcp errors may carry credentials: only the stage and the error type are shown.
    database = backend_db[0]
    _one_user_with_runs(database)
    FakeCorosCalendar().install(monkeypatch)

    async def failing_login(email, password, *args, **kwargs):
        raise RuntimeError(f"login refused for {email} / {password}")

    monkeypatch.setattr(sys.modules["coros_mcp.coros_api"], "login", failing_login)
    nightly = _install_cli(monkeypatch, database)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main()

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == "error: run_nightly: COROS read failed (RuntimeError)"
    assert CREDS["COROS_EMAIL"] not in out + err and CREDS["COROS_PASSWORD"] not in out + err


def test_cli_database_failure_exits_1_with_a_fixed_message(backend_db, monkeypatch, capsys):
    # [A6] An unmigrated database makes the first query fail.
    database = backend_db[0]
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    nightly = _install_cli(monkeypatch, database)

    with pytest.raises(SystemExit) as exit_info:
        nightly.main()

    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: run_nightly: database request failed"
    assert coros.login_calls == []


def test_cli_without_coros_credentials_exits_1_cleanly(tmp_path):
    # A real `python -m backend.nightly` run with no .env and no AWS secret: fixed message, no traceback.
    env = {k: v for k, v in os.environ.items() if k != "CADENCE_AWS_SECRET_ID"}
    env["PYTHONPATH"] = str(REPO_ROOT)
    result = subprocess.run(
        [sys.executable, "-m", "backend.nightly"], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=30
    )
    assert result.returncode == 1, result.stderr
    assert "run_nightly" in result.stderr
    assert "COROS credentials missing" in result.stderr
    assert "Traceback" not in result.stderr


def _outcome(status):
    return WorkoutOutcome(new_id(), "Tempo", status, None, 30, None)


@pytest.mark.parametrize(
    ("statuses", "extras", "planner", "expected"),
    [
        # [A1] an empty day the planner skips
        ([], 0, False, "0 completed, 0 partial, 0 missed, 0 extra; planner not needed"),
        # [A2] repeated statuses are counted, not just seen
        (["completed", "missed", "completed", "partial", "completed"], 2, True,
         "3 completed, 1 partial, 1 missed, 2 extra; planner needed"),
    ],
)
def test_summary_counts_each_outcome_status_and_extras_and_names_the_planner_decision(
    statuses, extras, planner, expected
):
    from backend.nightly import NightlyResult

    walk = {"sport_name": "Walk", "minutes": 17, "sport_type": 900}
    comparison = DayComparison([_outcome(s) for s in statuses], [walk] * extras)
    assert NightlyResult(comparison, planner, None).summary() == expected
