"""Pause and resume (`backend/plan_pause.py`): a paused plan leaves COROS, a resumed one comes back later.

The seam is the command `main()` (pause / resume). Only the system boundaries are faked: coros-mcp
(the shared in-memory calendar) and Turso (`backend_db` runs each test on both back ends).
"""

import json
import sys
from datetime import date, datetime, timedelta

import pytest

from backend import db
from tests.support.core_rows import new_id, plan_row, user_row, workout_row
from tests.support.fake_coros_api import COROS_CREDS as CREDS
from tests.support.fake_coros_api import MELBOURNE, FakeCorosCalendar, easy_run_steps


def _today():
    return datetime.now(MELBOURNE).date()


def _day(offset):
    return (_today() + timedelta(days=offset)).isoformat()


def _run_command(monkeypatch, database, *argv):
    from backend import plan_pause

    monkeypatch.setattr(plan_pause, "connect", lambda secrets: database)
    monkeypatch.setattr(plan_pause, "get_secrets", lambda: dict(CREDS))
    monkeypatch.setattr(sys, "argv", ["plan_pause", *argv])
    plan_pause.main()


def _calendar(coros):
    """(date, name) of every entry on the fake COROS calendar, sorted."""
    return sorted((date(e["happenDay"] // 10000, e["happenDay"] // 100 % 100, e["happenDay"] % 100).isoformat(),
                   e["name"]) for e in coros.entries)


def _plan(database, plan_id):
    [row] = database.execute("SELECT status, paused_on FROM plans WHERE id = ?", (plan_id,))
    return row["status"], row["paused_on"]


def test_pause_then_resume_takes_runs_off_coros_and_puts_them_back_later_once(backend_db, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    db.apply_migrations(database)
    user_id, plan_id = new_id(), new_id()
    easy_steps, long_steps = json.dumps(easy_run_steps(30)), json.dumps(easy_run_steps(45))
    database.batch([
        user_row(user_id),
        plan_row(plan_id, user_id),
        workout_row(user_id, plan_id, day=_day(-1), status="done", workout_id="yesterday",
                    steps_json=easy_steps, planned_duration_s=1800),
        workout_row(user_id, plan_id, day=_day(1), workout_id="easy", title="Easy run",
                    steps_json=easy_steps, planned_duration_s=1800),
        workout_row(user_id, plan_id, day=_day(2), status="skipped", workout_id="skipped",
                    steps_json=easy_steps, planned_duration_s=1800),
        workout_row(user_id, plan_id, day=_day(3), workout_id="long", title="Long run",
                    steps_json=long_steps, planned_duration_s=2700),
    ])
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    from backend.calendar_sync import sync_calendar

    sync_calendar(database, CREDS, user_id, _today())
    assert _calendar(coros) == [(_day(1), "Cadence · Easy run · 30 min"), (_day(3), "Cadence · Long run · 45 min")]

    # Pause from today: the plan is paused with today's date and its runs leave COROS.
    _run_command(monkeypatch, database, "pause")
    assert _plan(database, plan_id) == ("paused", _day(0)), backend_name
    assert coros.names() == []

    # A second pause is refused: there's no active plan left.
    with pytest.raises(SystemExit) as exit_info:
        _run_command(monkeypatch, database, "pause")
    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: no active plan"

    # Resume from today is refused: the run would be missed tonight without being on the watch.
    with pytest.raises(SystemExit) as exit_info:
        _run_command(monkeypatch, database, "resume", "--from", _day(0))
    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: resume from tomorrow or later"
    assert _plan(database, plan_id) == ("paused", _day(0))

    # Resume two days later: the remaining planned runs move 2 days later, replace-don't-edit.
    _run_command(monkeypatch, database, "resume", "--from", _day(2))
    assert _plan(database, plan_id) == ("active", None)

    rows = database.execute(
        "SELECT id, scheduled_date, status, title, steps_json, planned_duration_s, adjustment_id"
        " FROM workouts WHERE plan_id = ?",
        (plan_id,),
    )
    by_id = {r["id"]: r for r in rows}
    assert {i: (by_id[i]["scheduled_date"], by_id[i]["status"]) for i in ("yesterday", "easy", "skipped", "long")} == {
        "yesterday": (_day(-1), "done"),
        "easy": (_day(1), "replaced"),
        "skipped": (_day(2), "skipped"),
        "long": (_day(3), "replaced"),
    }
    moved = sorted(
        (r["scheduled_date"], r["status"], r["title"], r["steps_json"], r["planned_duration_s"])
        for i, r in by_id.items() if i not in ("yesterday", "easy", "skipped", "long")
    )
    assert moved == [
        (_day(3), "planned", "Easy run", easy_steps, 1800),
        (_day(5), "planned", "Long run", long_steps, 2700),
    ]
    adjustment_ids = {r["adjustment_id"] for i, r in by_id.items() if i not in ("yesterday", "easy", "skipped", "long")}
    [adjustment] = database.execute(
        "SELECT id, source, kind, used_ai FROM adjustments WHERE plan_id = ?", (plan_id,)
    )
    assert adjustment_ids == {adjustment["id"]}
    assert (adjustment["kind"], adjustment["used_ai"]) == ("pause", 0)

    # COROS has the runs again, at the moved dates.
    assert _calendar(coros) == [(_day(3), "Cadence · Easy run · 30 min"), (_day(5), "Cadence · Long run · 45 min")]

    # A sync right after has nothing to do: the resume's write was complete and idempotent.
    calls_before = list(coros.calls)
    again = sync_calendar(database, CREDS, user_id, _today())
    assert again.add == [] and again.remove == []
    assert coros.calls == calls_before


def test_pause_on_a_day_already_run_moves_that_days_run_too_and_resume_warns_past_the_target_date(backend_db):
    # Pausing on a run day: tonight's check skips the paused plan, so today's run isn't saved and moves on resume.
    database = backend_db[0]
    db.apply_migrations(database)
    from backend.plan_pause import LeftOff, pause_plan, resume_plan

    user_id, plan_id = new_id(), new_id()
    database.batch([
        user_row(user_id),
        plan_row(plan_id, user_id),  # starts 2026-11-16, 8 weeks
        ("UPDATE plans SET target_date = '2026-12-05' WHERE id = ?", (plan_id,)),
        workout_row(user_id, plan_id, day="2026-11-29", status="done"),
        workout_row(user_id, plan_id, day="2026-11-30", workout_id="today"),
        workout_row(user_id, plan_id, day="2026-12-02", workout_id="later"),
    ])

    paused = pause_plan(database, user_id, date(2026, 11, 30))
    assert (paused.paused_on, paused.left_off) == ("2026-11-30", LeftOff(week=3, weeks_total=8, done=1))

    resumed = resume_plan(database, user_id, date(2026, 12, 5), date(2026, 12, 7))

    assert (resumed.shift_days, resumed.moved, resumed.past_target) == (7, 2, True)
    rows = database.execute("SELECT id, scheduled_date, status FROM workouts WHERE plan_id = ? AND status != 'done'"
                            " ORDER BY scheduled_date", (plan_id,))
    assert [(r["scheduled_date"], r["status"]) for r in rows] == [
        ("2026-11-30", "replaced"), ("2026-12-02", "replaced"), ("2026-12-07", "planned"), ("2026-12-09", "planned"),
    ]
