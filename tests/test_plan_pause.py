"""Pause and resume (`backend/plan_pause.py`): a paused plan leaves COROS, a resumed one comes back later.

The seam is the command `main()` (pause / resume). Only the system boundaries are faked: coros-mcp
(the shared in-memory calendar) and Turso (`backend_db`).
"""

import json
import sys
from datetime import date, datetime, timedelta, timezone

import pytest

from tests.support.core_rows import freeze_plan_read, new_id, plan_row, planned_dates, seed_user_with_plan, user_row
from tests.support.core_rows import strength_push_rows, strength_workout_row, watch_walk_row, workout_row
from tests.support.account_logins import SECRET_WITH_OLD_LOGINS, STORED_COROS, STORED_LOGIN_KEYS, store_logins_from
from tests.support.fake_coros_api import FakeCorosCalendar, easy_run_steps, melbourne_day, melbourne_today, unreadable_secret
from tests.support.fake_coros_api import MELBOURNE

from tests.support.strength_replies import sample_strength_workout

CREDS = SECRET_WITH_OLD_LOGINS
LIGHT_LEGS = json.dumps(sample_strength_workout(sets_per_exercise=2))


def _run_command(monkeypatch, database, *argv, get_secrets=lambda: dict(CREDS)):
    from backend import plan_pause

    monkeypatch.setattr(plan_pause, "connect", lambda secrets: database)
    monkeypatch.setattr(plan_pause, "get_secrets", get_secrets)
    store_logins_from(database, STORED_LOGIN_KEYS)  # not the secret's old login, so a test can tell them apart
    monkeypatch.setattr(sys, "argv", ["plan_pause", *argv])
    plan_pause.main()


def _calendar(coros):
    """(date, name) of every entry on the fake COROS calendar, sorted."""
    return sorted((date(e["happenDay"] // 10000, e["happenDay"] // 100 % 100, e["happenDay"] % 100).isoformat(),
                   e["name"]) for e in coros.entries)


def _seed(database, *workouts, status="active", paused_on=None, target_date=None):
    """Migrate, add one user with a plan (starts 2026-11-16, 8 weeks), and insert `workout_row` kwargs."""
    user_id, plan_id = seed_user_with_plan(database, *workouts, status=status, paused_on=paused_on, target_date=target_date)
    return user_id, plan_id


def _plan(database, plan_id):
    [row] = database.execute("SELECT status, paused_on FROM plans WHERE id = ?", (plan_id,))
    return row["status"], row["paused_on"]


def test_pause_then_resume_takes_runs_off_coros_and_puts_them_back_later_once(backend_db, monkeypatch, capsys):
    database, backend_name, _, _ = backend_db
    easy_steps, long_steps = json.dumps(easy_run_steps(30)), json.dumps(easy_run_steps(45))
    easy = dict(steps_json=easy_steps, planned_duration_seconds=1800)
    user_id, plan_id = _seed(
        database,
        dict(day=melbourne_day(-1), status="completed", workout_id="yesterday", **easy),
        dict(day=melbourne_day(1), workout_id="easy", title="Easy run", **easy),
        dict(day=melbourne_day(2), status="skipped", workout_id="skipped", **easy),
        dict(day=melbourne_day(3), workout_id="long", title="Long run", steps_json=long_steps, planned_duration_seconds=2700),
    )
    database.execute("UPDATE workouts SET session_type = 'long_easy_run', why_today = 'Time on feet.' WHERE id = 'long'")
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    from backend.calendar_sync import sync_calendar

    sync_calendar(database, CREDS, user_id, melbourne_today())
    assert _calendar(coros) == [(melbourne_day(1), "Cadence · Easy run · 30 min"), (melbourne_day(3), "Cadence · Long run · 45 min")]

    # Pause from today: the plan is paused with today's date and its runs leave COROS.
    _run_command(monkeypatch, database, "pause")
    assert _plan(database, plan_id) == ("paused", melbourne_day(0)), backend_name
    assert coros.names() == []
    assert coros.login_calls[-1]["email"] == STORED_COROS["email"]  # [A6] her stored login, never the secret's

    # A second pause is refused: there's no active plan left.
    with pytest.raises(SystemExit) as exit_info:
        _run_command(monkeypatch, database, "pause")
    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: no active plan"

    # Resume from today is refused: the run would be missed tonight without being on the watch.
    with pytest.raises(SystemExit) as exit_info:
        _run_command(monkeypatch, database, "resume", "--from", melbourne_day(0))
    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: resume from tomorrow or later"
    assert _plan(database, plan_id) == ("paused", melbourne_day(0))

    # Resume two days later: the remaining planned runs move 2 days later, replace-don't-edit.
    _run_command(monkeypatch, database, "resume", "--from", melbourne_day(2))
    assert _plan(database, plan_id) == ("active", None)

    rows = database.execute(
        "SELECT id, scheduled_date, status, title, steps_json, planned_duration_seconds, session_type, why_today, adjustment_id"
        " FROM workouts WHERE plan_id = ?",
        (plan_id,),
    )
    by_id = {r["id"]: r for r in rows}
    assert {i: (by_id[i]["scheduled_date"], by_id[i]["status"]) for i in ("yesterday", "easy", "skipped", "long")} == {
        "yesterday": (melbourne_day(-1), "completed"),
        "easy": (melbourne_day(1), "replaced"),
        "skipped": (melbourne_day(2), "skipped"),
        "long": (melbourne_day(3), "replaced"),
    }
    moved = sorted(
        (r["scheduled_date"], r["status"], r["title"], r["steps_json"], r["planned_duration_seconds"], r["session_type"],
         r["why_today"])
        for i, r in by_id.items() if i not in ("yesterday", "easy", "skipped", "long")
    )
    assert moved == [  # the planner's kind of run and WHY TODAY line move with the run
        (melbourne_day(3), "planned", "Easy run", easy_steps, 1800, None, None),
        (melbourne_day(5), "planned", "Long run", long_steps, 2700, "long_easy_run", "Time on feet."),
    ]
    adjustment_ids = {r["adjustment_id"] for i, r in by_id.items() if i not in ("yesterday", "easy", "skipped", "long")}
    [adjustment] = database.execute(
        "SELECT id, source, kind, used_ai FROM adjustments WHERE plan_id = ?", (plan_id,)
    )
    assert adjustment_ids == {adjustment["id"]}
    assert (adjustment["kind"], adjustment["used_ai"]) == ("pause", 0)

    # COROS has the runs again, at the moved dates.
    assert _calendar(coros) == [(melbourne_day(3), "Cadence · Easy run · 30 min"), (melbourne_day(5), "Cadence · Long run · 45 min")]

    # A sync right after has nothing to do: the resume's write was complete and idempotent.
    calls_before = list(coros.calls)
    again = sync_calendar(database, CREDS, user_id, melbourne_today())
    assert again.add == [] and again.remove == []
    assert coros.calls == calls_before


def _paused_until(database, plan_id):
    [row] = database.execute("SELECT status, paused_until FROM plans WHERE id = ?", (plan_id,))
    return row["status"], row["paused_until"]


def test_pause_with_a_return_date_stores_the_last_day_off_refuses_today_or_earlier_and_resume_clears_it(
    backend_db, monkeypatch, capsys
):
    database = backend_db[0]
    user_id, plan_id = _seed(database, dict(day=melbourne_day(2), steps_json=json.dumps(easy_run_steps(30))))
    FakeCorosCalendar().install(monkeypatch)

    # Back today or earlier: refused before anything is written.
    for back in (melbourne_day(0), melbourne_day(-1)):
        with pytest.raises(SystemExit) as exit_info:
            _run_command(monkeypatch, database, "pause", "--back", back)
        assert exit_info.value.code == 1
        assert capsys.readouterr().err.strip() == "error: come back from tomorrow or later"
        assert _paused_until(database, plan_id) == ("active", None)

    # Back in 3 days: paused from today through the day before, and the command says when she's back.
    _run_command(monkeypatch, database, "pause", "--back", melbourne_day(3))
    assert _paused_until(database, plan_id) == ("paused", melbourne_day(2))
    assert _plan(database, plan_id) == ("paused", melbourne_day(0))
    [line] = [l for l in capsys.readouterr().out.splitlines() if l.startswith("paused from ")]
    assert line.startswith(f"paused from {melbourne_day(0)}: week ")
    assert line.endswith(f", back on {melbourne_day(3)}")

    # A manual resume before then still works and clears the return date.
    _run_command(monkeypatch, database, "resume")
    assert _paused_until(database, plan_id) == ("active", None)


def test_pause_on_a_day_already_run_moves_that_days_run_too_and_resume_warns_past_the_target_date(backend_db):
    # Pausing on a run day: tonight's check skips the paused plan, so today's run isn't saved and moves on resume.
    database = backend_db[0]
    from backend.plan_pause import LeftOff, pause_plan, resume_plan

    user_id, plan_id = _seed(
        database,
        dict(day="2026-11-29", status="completed"),
        dict(day="2026-11-30", workout_id="today"),
        dict(day="2026-12-02", workout_id="later"),
        target_date="2026-12-05",
    )

    paused = pause_plan(database, user_id, date(2026, 11, 30))
    assert (paused.paused_on, paused.left_off) == ("2026-11-30", LeftOff(week=3, weeks_total=8, done=1))

    resumed = resume_plan(database, user_id, date(2026, 12, 5), date(2026, 12, 7))

    assert (resumed.shift_days, resumed.moved, resumed.past_target) == (7, 2, True)
    rows = database.execute("SELECT id, scheduled_date, status FROM workouts WHERE plan_id = ? AND status != 'completed'"
                            " ORDER BY scheduled_date", (plan_id,))
    assert [(r["scheduled_date"], r["status"]) for r in rows] == [
        ("2026-11-30", "replaced"), ("2026-12-02", "replaced"), ("2026-12-07", "planned"), ("2026-12-09", "planned"),
    ]


def test_resume_moves_only_this_plans_planned_runs_from_the_pause_day_and_a_second_pause_moves_them_again(backend_db):
    # [A1] Rows before the pause day, missed rows, ad-hoc runs and another user's plan never move.
    database = backend_db[0]
    from backend.plan_pause import pause_plan, resume_plan

    user_id, plan_id = _seed(
        database,
        dict(day="2026-11-27", workout_id="unchecked"),  # still planned, before the pause: stays
        dict(day="2026-11-30", status="missed", workout_id="missed"),
        dict(day="2026-12-01", workout_id="a"),
        dict(day="2026-12-03", workout_id="b"),
    )
    other_user, other_plan = new_id(), new_id()
    database.batch([
        workout_row(user_id, None, day="2026-12-01", workout_id="adhoc"),
        user_row(other_user),
        plan_row(other_plan, other_user, status="paused"),
        ("UPDATE plans SET paused_on = '2026-11-29' WHERE id = ?", (other_plan,)),
        workout_row(other_user, other_plan, day="2026-12-01", workout_id="other"),
    ])

    pause_plan(database, user_id, date(2026, 11, 28))
    first = resume_plan(database, user_id, date(2026, 12, 1), date(2026, 12, 2))  # 4 days
    assert (first.shift_days, first.moved) == (4, 2)
    assert planned_dates(database, plan_id) == ["2026-11-27", "2026-12-05", "2026-12-07"]

    # A second holiday: shifted from its own pause day, and the first move's rows move again.
    pause_plan(database, user_id, date(2026, 12, 6))
    second = resume_plan(database, user_id, date(2026, 12, 6), date(2026, 12, 9))  # 3 days
    assert (second.shift_days, second.moved) == (3, 1)
    assert planned_dates(database, plan_id) == ["2026-11-27", "2026-12-05", "2026-12-10"]
    assert len(database.execute("SELECT id FROM adjustments WHERE plan_id = ? AND kind = 'pause'", (plan_id,))) == 2

    untouched = database.execute(
        "SELECT id, scheduled_date, status, plan_id FROM workouts WHERE id IN ('unchecked', 'missed', 'adhoc', 'other')"
    )
    assert {r["id"]: (r["scheduled_date"], r["status"]) for r in untouched} == {
        "unchecked": ("2026-11-27", "planned"),
        "missed": ("2026-11-30", "missed"),
        "adhoc": ("2026-12-01", "planned"),
        "other": ("2026-12-01", "planned"),
    }
    [other] = database.execute("SELECT status, paused_on FROM plans WHERE id = ?", (other_plan,))
    assert (other["status"], other["paused_on"]) == ("paused", "2026-11-29")


@pytest.mark.parametrize(
    "plan_status, paused_on, first_day, message",
    [
        ("active", None, date(2026, 12, 2), "no paused plan"),
        ("paused", None, date(2026, 12, 2), "paused without a pause date: set status by hand"),
    ],
)
def test_refused_pause_or_resume_says_why_and_changes_nothing(backend_db, plan_status, paused_on, first_day, message):
    # [A2] first_day None = a pause attempt.
    database = backend_db[0]
    from backend.plan_pause import PlanPauseError, pause_plan, resume_plan

    user_id, plan_id = _seed(database, dict(day="2026-12-03"), status=plan_status, paused_on=paused_on)
    today = date(2026, 12, 1)

    with pytest.raises(PlanPauseError) as error:
        if first_day is None:
            pause_plan(database, user_id, today)
        else:
            resume_plan(database, user_id, today, first_day)

    assert str(error.value) == message
    [plan] = database.execute("SELECT status, paused_on FROM plans WHERE id = ?", (plan_id,))
    assert (plan["status"], plan["paused_on"]) == (plan_status, paused_on)
    assert planned_dates(database, plan_id) == ["2026-12-03"]
    assert database.execute("SELECT id FROM adjustments") == []


def test_a_resume_that_fails_part_way_writes_nothing_and_the_command_says_database_failed(
    backend_db, monkeypatch, capsys
):
    # [A3] One transaction: a refused insert (a done row already on the moved day) leaves the plan paused.
    database = backend_db[0]
    user_id, plan_id = _seed(
        database, dict(day=melbourne_day(1), workout_id="tomorrow"), status="paused", paused_on=melbourne_day(0)
    )
    database.execute(*workout_row(user_id, plan_id, day=melbourne_day(3), status="completed", workout_id="clash"))
    FakeCorosCalendar().install(monkeypatch)

    with pytest.raises(SystemExit) as exit_info:
        _run_command(monkeypatch, database, "resume", "--from", melbourne_day(2))

    assert exit_info.value.code == 1
    assert capsys.readouterr().err.strip() == "error: database request failed"
    assert _plan(database, plan_id) == ("paused", melbourne_day(0))
    [row] = database.execute("SELECT scheduled_date, status FROM workouts WHERE id = 'tomorrow'")
    assert (row["scheduled_date"], row["status"]) == (melbourne_day(1), "planned")
    assert database.execute("SELECT id FROM adjustments") == []
    assert len(database.execute("SELECT id FROM workouts WHERE plan_id = ?", (plan_id,))) == 2


@pytest.mark.parametrize(
    "plan_status, paused_on, command",
    [("active", None, "pause"), ("paused", melbourne_day(-1), "resume")],
)
def test_unreadable_secret_exits_1_with_a_fixed_message_and_leaves_the_plan(
    backend_db, monkeypatch, capsys, plan_status, paused_on, command
):
    database = backend_db[0]
    _, plan_id = _seed(database, dict(day=melbourne_day(1)), status=plan_status, paused_on=paused_on)
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)

    with pytest.raises(SystemExit) as exit_info:
        _run_command(monkeypatch, database, command, get_secrets=unreadable_secret)

    out, err = capsys.readouterr()
    assert exit_info.value.code == 1
    assert err.strip() == "error: could not read secret"
    assert CREDS["COROS_PASSWORD"] not in out + err
    assert _plan(database, plan_id) == (plan_status, paused_on)
    assert coros.login_calls == []


def test_resume_defaults_to_tomorrow_and_keeps_the_database_when_the_coros_write_fails(
    backend_db, monkeypatch, capsys
):
    # [A4] The database is the source of truth: a failed COROS write after resume leaves the plan resumed.
    database = backend_db[0]
    user_id, plan_id = _seed(
        database, dict(day=melbourne_day(1), steps_json=json.dumps(easy_run_steps(30))), status="paused", paused_on=melbourne_day(-2)
    )
    FakeCorosCalendar(copies=2).install(monkeypatch)  # COROS makes two copies: the sync refuses it

    with pytest.raises(SystemExit) as exit_info:
        _run_command(monkeypatch, database, "resume")

    assert exit_info.value.code == 1
    captured = capsys.readouterr()
    assert captured.err.strip() == "error: COROS write failed"
    assert f"resumed from {melbourne_day(1)}: 1 runs moved 3 days later" in captured.out
    assert _plan(database, plan_id) == ("active", None)
    assert planned_dates(database, plan_id) == [melbourne_day(4)]


@pytest.mark.parametrize(
    "target_date, workout_day, expected",
    [
        ("2026-12-10", "2026-12-03", (1, False)),  # moved to 12-10: on the target is fine
        ("2026-12-01", None, (0, False)),  # nothing left to move
    ],
)
def test_resume_warns_only_when_a_moved_run_lands_after_the_target_date(backend_db, target_date, workout_day, expected):
    # [A6] Shift is 7 days.
    database = backend_db[0]
    from backend.plan_pause import resume_plan

    workouts = [dict(day=workout_day)] if workout_day else []
    user_id, _ = _seed(database, *workouts, status="paused", paused_on="2026-12-01", target_date=target_date)

    resumed = resume_plan(database, user_id, date(2026, 12, 7), date(2026, 12, 8))

    assert (resumed.moved, resumed.past_target) == expected


@pytest.mark.parametrize(
    "paused_until, expected",
    [(None, (True, "2026-11-28")), ("2026-12-01", (True, "2026-11-28")), ("2026-11-30", (True, "2026-11-28"))],
    ids=["until resumed", "paused through today", "past its last day off: paused until resumed"],
)
def test_read_pause_state_matches_the_live_filter_and_ignores_other_users(backend_db, paused_until, expected):
    # [A7]
    database = backend_db[0]
    from backend.plan_pause import read_pause_state

    user_id, plan_id = _seed(database, status="paused", paused_on="2026-11-28")
    database.execute("UPDATE plans SET paused_until = ? WHERE id = ?", (paused_until, plan_id))
    other_user = new_id()
    database.execute(*user_row(other_user))

    state = read_pause_state(database, user_id)

    assert (state.paused, state.paused_on) == expected
    assert read_pause_state(database, other_user).paused is False


def test_an_app_resume_starts_tomorrow_in_melbourne_until_22_00_then_the_day_after():
    from backend.plan_pause import resume_first_day

    cases = [
        # (Melbourne wall time on Tue 1 Dec 2026 (AEDT, UTC+11) or a UTC instant, first day back)
        (datetime(2026, 12, 1, 21, 59, tzinfo=MELBOURNE), date(2026, 12, 2)),
        (datetime(2026, 12, 1, 22, 0, tzinfo=MELBOURNE), date(2026, 12, 3)),
        (datetime(2026, 12, 1, 23, 30, tzinfo=MELBOURNE), date(2026, 12, 3)),
        (datetime(2026, 12, 2, 0, 30, tzinfo=MELBOURNE), date(2026, 12, 3)),
        (datetime(2026, 12, 1, 11, 0, tzinfo=timezone.utc), date(2026, 12, 3)),  # 22:00 in Melbourne
    ]
    for now, first_day in cases:
        assert resume_first_day(now) == first_day, now


@pytest.mark.parametrize("resume, first_day, shift, planned", [
    ("by_hand", date(2026, 11, 29), 0, ["2026-11-30", "2026-12-02"]),  # paused and back before Mon 30 Nov
    ("by_hand", date(2026, 12, 2), 2, ["2026-12-02", "2026-12-04"]),  # back on Wed: only Mon and Tue were missed
], ids=["back_before_the_start", "back_in_week_1"])
def test_a_pause_before_the_plan_starts_moves_runs_only_by_the_plan_days_she_was_off(
        backend_db, resume, first_day, shift, planned):
    database = backend_db[0]
    from backend.plan_pause import pause_plan, read_pause_state, resume_if_due, resume_plan

    user_id, plan_id = seed_user_with_plan(database, dict(day="2026-11-30"), dict(day="2026-12-02"),
                                           start_date="2026-11-30")
    paused_on = date(2026, 11, 26)
    if resume == "one_week":
        pause_plan(database, user_id, paused_on, paused_on + timedelta(days=7))
        resumed = resume_if_due(database, user_id, first_day - timedelta(days=1), read_pause_state(database, user_id))
    else:
        pause_plan(database, user_id, paused_on)
        resumed = resume_plan(database, user_id, first_day - timedelta(days=1), first_day)

    assert (resumed.shift_days, resumed.moved) == (shift, 2 if shift else 0)
    assert planned_dates(database, plan_id) == planned
    assert _plan(database, plan_id) == ("active", None)
    assert len(database.execute("SELECT id FROM adjustments WHERE plan_id = ? AND kind = 'pause'", (plan_id,))) == 1


@pytest.mark.parametrize("plan_first_day, runs, resume_on, shift, planned, start_date, first_day", [
    # Week 1 from Mon 30 Nov, she starts Wed 2 Dec; paused Thu 26 Nov. Back Thu 3 Dec: she missed only Wednesday, so
    # her runs move one day (not three, from the Monday) and her first day moves with them, in the same week.
    ("2026-12-02", ["2026-12-02", "2026-12-04"], date(2026, 12, 3), 1, ["2026-12-03", "2026-12-05"], "2026-11-30", "2026-12-03"),
    # Back on her first day: nothing moves, the plan keeps its days.
    ("2026-12-02", ["2026-12-02", "2026-12-04"], date(2026, 12, 2), 0, ["2026-12-02", "2026-12-04"], "2026-11-30", "2026-12-02"),
    # A Monday start keeps its Monday first day, as before.
    ("2026-11-30", ["2026-11-30", "2026-12-02"], date(2026, 12, 2), 2, ["2026-12-02", "2026-12-04"], "2026-11-30", "2026-11-30"),
], ids=["mid_week_back_in_week_1", "mid_week_back_on_first_day", "monday_start"])
def test_a_pause_before_a_mid_week_start_moves_her_first_day_and_week_1_with_her_runs(
        backend_db, plan_first_day, runs, resume_on, shift, planned, start_date, first_day):
    database = backend_db[0]
    from backend.plan_pause import pause_plan, resume_plan

    user_id, plan_id = seed_user_with_plan(database, *[dict(day=day) for day in runs],
                                           start_date="2026-11-30", first_day=plan_first_day)
    pause_plan(database, user_id, date(2026, 11, 26))
    resumed = resume_plan(database, user_id, resume_on - timedelta(days=1), resume_on)

    [row] = database.execute("SELECT start_date, COALESCE(first_day, start_date) AS first_day FROM plans WHERE id = ?",
                             (plan_id,))
    assert resumed.shift_days == shift
    assert planned_dates(database, plan_id) == planned
    assert (row["start_date"], row["first_day"]) == (start_date, first_day)
    assert resumed.plan_start == first_day  # the app's firstPlanDay after the resume


def test_resume_moves_every_run_even_onto_a_day_she_skipped(backend_db):
    # Shift is 7 days. She skipped Fri 11 Dec ahead of the pause: resume still moves Fri 4 Dec's run there (only a
    # check-in keeps skipped days free), so it counts as moved and lands past the goal date.
    database = backend_db[0]
    from backend.plan_pause import resume_plan

    user_id, plan_id = _seed(
        database,
        dict(day="2026-12-02", workout_id="kept"),
        dict(day="2026-12-04", workout_id="moved"),
        dict(day="2026-12-11", status="skipped", skip_reason="too-busy", workout_id="skip"),
        status="paused", paused_on="2026-12-01", target_date="2026-12-10",
    )

    resumed = resume_plan(database, user_id, date(2026, 12, 7), date(2026, 12, 8))

    assert (resumed.moved, resumed.past_target) == (2, True)
    rows = database.execute("SELECT id, scheduled_date, status FROM workouts WHERE plan_id = ? ORDER BY scheduled_date,"
                            " status", (plan_id,))
    assert [(r["scheduled_date"], r["status"]) for r in rows] == [
        ("2026-12-02", "replaced"), ("2026-12-04", "replaced"), ("2026-12-09", "planned"), ("2026-12-11", "planned"),
        ("2026-12-11", "skipped"),
    ]


# Paused Tue 1 Dec, back Tue 8: Wed 2's long run moves to Wed 9, beside Thursday 10's light leg day (strength days
# stay), and Fri 4's easy run to Fri 11, beside Saturday 12's light leg day, which is fine. Thursday's becomes upper
# body and core with a copy of the plan's upper workout; with none it's taken off; once sent to the GM2 it stays, and then
# Saturday's is that week's second leg day beside a run, so it changes instead. No coach.
KEPT_LIGHT = ("planned", "legs", LIGHT_LEGS)
UPPER_COPY = ("planned", "upper_core", "upper saved")


@pytest.mark.parametrize("upper_saved, sent, days, line", [
    (True, False, (UPPER_COPY, KEPT_LIGHT), "made upper body and core: 2026-12-10"),
    (False, False, (("replaced", "legs", LIGHT_LEGS), KEPT_LIGHT), "taken off: 2026-12-10"),
    (True, True, (KEPT_LIGHT, UPPER_COPY),
     "made upper body and core: 2026-12-12; already sent to the GM2, left as they are: 2026-12-10"),
], ids=["made_upper_core", "taken_off_without_an_upper_workout", "already_sent_stays"])
def test_resume_changes_an_unsent_leg_day_a_moved_hard_or_long_run_now_sits_beside(
        backend_db, upper_saved, sent, days, line):
    database = backend_db[0]
    from backend.plan_pause import resume_plan

    user_id, plan_id = _seed(database, dict(day="2026-12-02", session_type="long_easy_run", workout_id="long"),
                             dict(day="2026-12-04", session_type="easy_run", workout_id="easy"),
                             status="paused", paused_on="2026-12-01")
    rows = [strength_workout_row(user_id, plan_id, day=day, steps_json=LIGHT_LEGS, strength_id=day)
            for day in ("2026-12-10", "2026-12-12")]
    if upper_saved:
        rows.append(strength_workout_row(user_id, plan_id, day="2026-11-30", focus="upper_core", title="Upper body",
                                         steps_json="upper saved", status="completed"))
    if sent:
        rows += strength_push_rows(user_id, "2026-12-10", "2026-12-10")
    database.batch(rows)
    database.execute("UPDATE workouts SET strength_progress_json = '{}' WHERE type = 'strength'")

    resumed = resume_plan(database, user_id, date(2026, 12, 7), date(2026, 12, 8))

    strength = {row["id"]: (row["status"], row["session_type"], row["steps_json"]) for row in database.execute(
        "SELECT id, status, session_type, steps_json FROM workouts WHERE type = 'strength' AND id LIKE '2026-12-1%'")}
    assert strength == dict(zip(("2026-12-10", "2026-12-12"), days))
    # Why the old weights were set goes with the leg workout a copy replaced.
    cleared = database.execute("SELECT session_type FROM workouts WHERE type = 'strength'"
                               " AND strength_progress_json IS NULL")
    assert [row["session_type"] for row in cleared] == ["upper_core"] * days.count(UPPER_COPY)
    assert resumed.leg_days_line() == f"leg days next to a moved run: {line}"


# [A1] Paused Tue 1 Dec, back Tue 8: Fri 4's easy run moves to Fri 11, beside Saturday 12's full-size leg day: an easy
# run may sit only beside a light one, so it becomes upper body and core.
def test_resume_makes_a_full_size_leg_day_a_moved_easy_run_now_sits_beside_upper_body_and_core(backend_db):
    database = backend_db[0]
    from backend.plan_pause import resume_plan

    user_id, plan_id = _seed(database, dict(day="2026-12-04", session_type="easy_run", workout_id="easy"),
                             status="paused", paused_on="2026-12-01")
    database.batch([
        strength_workout_row(user_id, plan_id, day="2026-12-12", strength_id="leg",
                             steps_json=json.dumps(sample_strength_workout(sets_per_exercise=3))),
        strength_workout_row(user_id, plan_id, day="2026-11-30", focus="upper_core", title="Upper body",
                             steps_json="upper saved", status="completed"),
    ])

    resume_plan(database, user_id, date(2026, 12, 7), date(2026, 12, 8))

    [row] = database.execute("SELECT status, session_type, steps_json FROM workouts WHERE id = 'leg'")
    assert (row["status"], row["session_type"], row["steps_json"]) == UPPER_COPY


def test_resume_leaves_a_leg_day_alone_when_no_moved_run_comes_next_to_it(backend_db):
    # A full-size leg day Fri 18 Dec with a run she added on Sat 19 beside it: it already broke the rule before the
    # pause, and the run the resume moves (Wed 2 to Wed 9) lands nowhere near it.
    database = backend_db[0]
    from backend.plan_pause import resume_plan

    user_id, plan_id = _seed(database, dict(day="2026-12-02", session_type="long_easy_run", workout_id="long"),
                             status="paused", paused_on="2026-12-01")
    database.batch([
        strength_workout_row(user_id, plan_id, day="2026-12-18", strength_id="fri",
                             steps_json=json.dumps(sample_strength_workout(sets_per_exercise=3))),
        workout_row(user_id, None, day="2026-12-19", title="Added run", session_type="easy_run"),
    ])

    resumed = resume_plan(database, user_id, date(2026, 12, 7), date(2026, 12, 8))

    [fri] = database.execute("SELECT status, session_type FROM workouts WHERE id = 'fri'")
    assert (fri["status"], fri["session_type"], resumed.leg_days_line()) == ("planned", "legs", None)


def test_resume_still_takes_off_a_leg_day_that_already_had_a_run_beside_it_when_a_moved_long_run_lands_on_its_other_side(
    backend_db,
):
    # [A2] A full-size leg day Fri 18 Dec with a run she added on Sat 19 (allowed before added runs were checked). The
    # resume moves Thu 10's long run a week to Thu 17: a long run beside a leg day is new trouble the resume caused,
    # so the leg day can't stay just because it already broke the rule on its other side.
    database = backend_db[0]
    from backend.plan_pause import resume_plan

    user_id, plan_id = _seed(database, dict(day="2026-12-10", session_type="long_easy_run", workout_id="long"),
                             status="paused", paused_on="2026-12-01")
    database.batch([
        strength_workout_row(user_id, plan_id, day="2026-12-18", strength_id="fri",
                             steps_json=json.dumps(sample_strength_workout(sets_per_exercise=3))),
        workout_row(user_id, None, day="2026-12-19", title="Added run", session_type="easy_run"),
    ])

    resumed = resume_plan(database, user_id, date(2026, 12, 7), date(2026, 12, 8))

    assert database.execute("SELECT scheduled_date FROM workouts WHERE session_type = 'long_easy_run'"
                            " AND status = 'planned'") == [{"scheduled_date": "2026-12-17"}]
    [fri] = database.execute("SELECT status FROM workouts WHERE id = 'fri'")
    assert (fri["status"], resumed.legs_removed) == ("replaced", ("2026-12-18",))


def test_resume_changes_the_unsent_leg_day_when_a_moved_run_makes_a_sent_one_the_weeks_second_beside_a_run(backend_db):
    # [A4] Paused Tue 1 Dec, back Tue 8: Wed 2's easy run moves to Wed 9, beside Thursday 10's light leg day (unsent).
    # Saturday 12's light leg day, already sent to the GM2, has her added easy run on Fri 11 beside it. The week now
    # has two leg days beside a run (at most one): the sent one stays, so the unsent Thursday must change.
    database = backend_db[0]
    from backend.plan_pause import resume_plan

    user_id, plan_id = _seed(database, dict(day="2026-12-02", session_type="easy_run", workout_id="easy"),
                             status="paused", paused_on="2026-12-01")
    database.batch([
        *(strength_workout_row(user_id, plan_id, day=day, steps_json=LIGHT_LEGS, strength_id=day)
          for day in ("2026-12-10", "2026-12-12")),
        strength_workout_row(user_id, plan_id, day="2026-11-30", focus="upper_core", title="Upper body",
                             steps_json="upper saved", status="completed"),
        workout_row(user_id, None, day="2026-12-11", title="Added run", session_type="easy_run"),
        *strength_push_rows(user_id, "2026-12-12", "2026-12-12"),
    ])

    resume_plan(database, user_id, date(2026, 12, 7), date(2026, 12, 8))

    legs_beside_a_run = database.execute(
        "SELECT id FROM workouts WHERE type = 'strength' AND status = 'planned' AND session_type = 'legs'"
        " AND id IN ('2026-12-10', '2026-12-12')")
    assert legs_beside_a_run == [{"id": "2026-12-12"}]


def test_the_earliest_change_day_is_the_resume_day_but_never_before_tomorrow_in_her_own_time_zone():
    from backend.plan_pause import earliest_change_day

    at_9pm = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)  # 21:00 Tue 1 Dec in Melbourne
    cases = [
        # (now, her today, earliest change day)
        (at_9pm, date(2026, 12, 1), date(2026, 12, 2)),
        (datetime(2026, 12, 1, 11, 30, tzinfo=timezone.utc), date(2026, 12, 1), date(2026, 12, 3)),  # 22:30
        (at_9pm, date(2026, 12, 2), date(2026, 12, 3)),  # her time zone is already on Wed
    ]
    for now, today, earliest in cases:
        assert earliest_change_day(now, today) == earliest, (now, today)


def _without_resume_id(back):
    """`read_return_from_break`'s reply without the resume's id (a fresh uuid each run)."""
    return back and {key: value for key, value in back.items() if key != "resume_id"}


@pytest.mark.parametrize(
    "last_run, plan_run, night, coach_source, expected",
    [
        ("2026-11-08", False, "2026-11-21", None, {"days_off": 14, "first_run_back": "2026-11-22"}),
        ("2026-10-25", True, "2026-11-22", None, None),
        ("2026-10-25", True, "2026-11-20", ("nightly", True), None),
        ("2026-10-25", True, "2026-11-20", ("check_in", True), None),
        ("2026-10-25", True, "2026-11-20", ("nightly", False), {"days_off": 28, "first_run_back": "2026-11-22"}),
    ],
    ids=["14 days, a one-off run during the pause",
         "the night of the first run back", "the coach already eased it", "a check-in already changed it",
         "a plain-code move of a missed run isn't the coach"],
)
def test_a_long_break_is_14_or_more_days_without_a_run_up_to_the_first_run_back_until_the_coach_acts(
    backend_db, last_run, plan_run, night, coach_source, expected
):
    # Plan starts 1 Oct, paused 1 Nov, resumed on 20 Nov from 21 Nov: the 2 Nov run moves to 22 Nov.
    database = backend_db[0]
    from backend.plan_pause import read_return_from_break, resume_plan
    from backend.planned_workouts import adjustment_insert

    user_id, plan_id = seed_user_with_plan(database, dict(day="2026-11-02", workout_id="first back"),
                                           status="paused", paused_on="2026-11-01", start_date="2026-10-01")
    if last_run:
        database.batch([workout_row(user_id, plan_id if plan_run else None, day=last_run, status="completed")])
    database.batch([watch_walk_row(user_id, day="2026-11-15")])  # a walk during the break doesn't end it
    resume_plan(database, user_id, date(2026, 11, 20), date(2026, 11, 21))
    if coach_source:  # a nightly or check-in change a minute after the resume (`pause` kind: never taken for it)
        source, used_ai = coach_source
        later = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(timespec="seconds")
        database.batch([adjustment_insert(new_id(), user_id, plan_id, source, "pause", "Eased.", used_ai, later)])

    assert _without_resume_id(read_return_from_break(database, user_id, date.fromisoformat(night))) == expected


def test_a_long_break_is_flagged_once_per_resume_once_its_first_week_back_is_eased(backend_db):
    # A week back already easy saves no adjustment, so the resume itself records that it was handled.
    database = backend_db[0]
    from backend.plan_pause import mark_break_eased, read_return_from_break, resume_plan

    user_id, _ = seed_user_with_plan(database, dict(day="2026-11-02", workout_id="first back"),
                                     status="paused", paused_on="2026-11-01", start_date="2026-10-01")
    resume_plan(database, user_id, date(2026, 11, 20), date(2026, 11, 21))
    back = read_return_from_break(database, user_id, date(2026, 11, 20))
    assert back is not None

    mark_break_eased(database, back["resume_id"], datetime.now(timezone.utc))

    assert read_return_from_break(database, user_id, date(2026, 11, 20)) is None
    assert read_return_from_break(database, user_id, date(2026, 11, 21)) is None


@pytest.mark.parametrize("change", ["skipped", "replaced"], ids=["first run skipped", "first run moved"])
def test_the_first_run_back_is_her_earliest_planned_run_from_the_resume_so_a_skip_or_move_keeps_the_flag(
    backend_db, change
):
    # The resume moves 2 Nov → 22 Nov and 4 Nov → 24 Nov. Skipping (or moving away) the 22 Nov run makes 24 Nov
    # the first run back, so the night of 22 Nov is still before it.
    database = backend_db[0]
    from backend.plan_pause import read_return_from_break, resume_plan

    user_id, plan_id = seed_user_with_plan(database, dict(day="2026-11-02", workout_id="first back"),
                                           dict(day="2026-11-04", workout_id="second back"),
                                           status="paused", paused_on="2026-11-01", start_date="2026-10-01")
    resume_plan(database, user_id, date(2026, 11, 20), date(2026, 11, 21))
    database.execute("UPDATE workouts SET status = ? WHERE plan_id = ? AND scheduled_date = '2026-11-22'"
                     " AND status = 'planned'", (change, plan_id))

    assert _without_resume_id(read_return_from_break(database, user_id, date(2026, 11, 22))) == {
        "days_off": 54, "first_run_back": "2026-11-24"}


def _resume_twice_from_one_paused_read(database, monkeypatch, user_id, first_resume_day, between=None):
    """The nightly check and the app both read the plan as paused (2026-12-01) on 7 Dec, then both resume: the first
    from `first_resume_day`, the second (the race's loser) from its stale read. `between` runs after the first."""
    from backend import plan_pause

    [plan] = database.execute("SELECT id FROM plans WHERE user_id = ? AND status = 'paused'", (user_id,))
    freeze_plan_read(database, monkeypatch, plan["id"])
    today = date(2026, 12, 7)
    second_day = date(2026, 12, 9) if first_resume_day == date(2026, 12, 8) else date(2026, 12, 8)
    plan_pause.resume_plan(database, user_id, today, first_resume_day)
    if between:
        between()
    with pytest.raises(plan_pause.PlanPauseError) as error:
        plan_pause.resume_plan(database, user_id, today, second_day)
    return error.value


@pytest.mark.parametrize("first_resume_day", [date(2026, 12, 8), date(2026, 12, 9)], ids=["nightly-first", "app-first"])
def test_a_second_resume_from_a_stale_paused_read_saves_nothing_and_says_already_resumed(
    backend_db, monkeypatch, first_resume_day
):
    database = backend_db[0]
    from backend import plan_pause

    user_id, plan_id = _seed(
        database, dict(day="2026-12-03", workout_id="a"), dict(day="2026-12-05", workout_id="b"),
        status="paused", paused_on="2026-12-01",
    )

    error = _resume_twice_from_one_paused_read(database, monkeypatch, user_id, first_resume_day)

    assert isinstance(error, plan_pause.PlanAlreadyResumed)  # a PlanPauseError, so the app still answers 409
    shift = (first_resume_day - date(2026, 12, 1)).days
    assert planned_dates(database, plan_id) == [
        (date(2026, 12, 3) + timedelta(days=shift)).isoformat(), (date(2026, 12, 5) + timedelta(days=shift)).isoformat()]
    assert len(database.execute("SELECT id FROM adjustments WHERE plan_id = ? AND kind = 'pause'", (plan_id,))) == 1
    assert len(database.execute("SELECT id FROM workouts WHERE plan_id = ?", (plan_id,))) == 4
    assert _plan(database, plan_id) == ("active", None)


def test_a_stale_resume_after_a_resume_and_a_new_pause_saves_nothing_and_keeps_the_new_pause(backend_db, monkeypatch):
    database = backend_db[0]
    from backend import plan_pause

    user_id, plan_id = _seed(
        database, dict(day="2026-12-03", workout_id="a"), dict(day="2026-12-05", workout_id="b"),
        status="paused", paused_on="2026-12-01",
    )

    error = _resume_twice_from_one_paused_read(
        database, monkeypatch, user_id, date(2026, 12, 8),
        between=lambda: database.execute(
            "UPDATE plans SET status = 'paused', paused_on = '2026-12-09' WHERE id = ?", (plan_id,)))

    assert isinstance(error, plan_pause.PlanAlreadyResumed)
    assert _plan(database, plan_id) == ("paused", "2026-12-09")
    assert planned_dates(database, plan_id) == ["2026-12-10", "2026-12-12"]
    assert len(database.execute("SELECT id FROM adjustments WHERE plan_id = ? AND kind = 'pause'", (plan_id,))) == 1


def test_a_pause_from_a_stale_active_read_saves_nothing_and_says_why(backend_db, monkeypatch):
    database = backend_db[0]
    from backend import plan_pause

    user_id, plan_id = _seed(database, dict(day="2026-12-03", workout_id="a"))
    freeze_plan_read(database, monkeypatch, plan_id)
    database.execute("UPDATE plans SET status = 'paused', paused_on = '2026-12-01' WHERE id = ?", (plan_id,))

    with pytest.raises(plan_pause.PlanPauseError, match="nothing saved"):
        plan_pause.pause_plan(database, user_id, date(2026, 12, 2), back_on=date(2026, 12, 9))

    assert _plan(database, plan_id) == ("paused", "2026-12-01")
    assert _paused_until(database, plan_id) == ("paused", None)


def test_after_a_resume_from_a_pause_in_week_1_before_her_mid_week_start_plan_week_1_holds_her_moved_runs(backend_db):
    # [A1] Week 1 from Mon 30 Nov, she starts Wed 2 Dec; paused Tue 1 Dec (in week 1, before her first day), back
    # Tue 8 Dec: her runs move 6 days. The Plan screen's week 1 is the week they landed in, from her new first day.
    database = backend_db[0]
    from backend.plan_overview import build_plan_overview
    from backend.plan_pause import pause_plan, resume_plan

    user_id, plan_id = seed_user_with_plan(database, dict(day="2026-12-02"), dict(day="2026-12-04"),
                                           dict(day="2026-12-07"), start_date="2026-11-30", first_day="2026-12-02")
    pause_plan(database, user_id, date(2026, 12, 1))
    resume_plan(database, user_id, date(2026, 12, 7), date(2026, 12, 8))

    reply = build_plan_overview(database, user_id, date(2026, 12, 7))
    week_1 = reply["weeks"][0]
    assert reply["firstPlanDay"] == "2026-12-08"
    assert [day["date"] for day in week_1["days"]][0] == "2026-12-08"
    assert [day["date"] for day in week_1["days"] if day["kind"] != "rest"] == ["2026-12-08", "2026-12-10", "2026-12-13"]
