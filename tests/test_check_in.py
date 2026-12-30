"""The missed-runs check-in (`backend/check_in.py`): the background worker that asks the coach with her reason.

Seam: `start_check_in(database, user_id, reason, now)` records a running check-in, then
`run_check_in(database, secrets, check_in_id, today, client=...)` does the work. Only the system boundaries are
faked: the Claude client, coros-mcp and Turso. The addresses the app calls are covered in tests/test_app_api.py.
"""

import json
import re
from datetime import date, datetime, timedelta, timezone

import pytest

from backend import check_in, plan_generation_runs
from backend.exercise_catalog import refresh_exercise_catalog
from backend.planned_workouts import plan_week, read_active_plan
from backend.user_time_zone import utc_stamp
from tests.support.core_rows import (
    new_id, plan_week_row, save_adjustment, save_pace_change, seed_user_with_plan, watch_walk_row, workout_row,
)
from tests.support.core_rows import strength_workout_row
from tests.support.fake_claude_client import FakeClient, RunsDuringCall, SavesAdjustmentDuringCall, tagged_block
from tests.support.account_logins import STORED_COROS, store_login
from tests.support.coach_usage import refused_at_limit, take_places, usage_kinds
from tests.support.database import CountingDatabase
from tests.support.coach_jobs import (
    COACH_JOB_SECRET as CREDS, WEDNESDAY, WEDNESDAY_NOON, coros_sync_down, job_status, no_job_seen_running, pause_plan,
)
from tests.support.fake_coros_api import FakeCorosCalendar, add_linked_added_walk, easy_run_steps, melbourne_today
from tests.support.plan_replies import change, easy_run_workout
from tests.support.strength_replies import LIBRARY, OWNED

EASY_STEPS = json.dumps(easy_run_steps(30))


def _seeded(backend_db, **plan):
    """Saturday done, Monday and Tuesday missed, Thursday and Saturday still planned; her COROS login is stored.
    `plan` overrides plan columns."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, **plan)
    store_login(database, user_id, "coros", STORED_COROS)
    days = {"sat_done": ("2026-11-21", "completed"), "mon": ("2026-11-23", "missed"), "tue": ("2026-11-24", "missed"),
            "thu": ("2026-11-26", "planned"), "sat": ("2026-11-28", "planned")}
    ids = {key: new_id() for key in days}
    database.batch([
        workout_row(user_id, plan_id, day=day, status=status, workout_id=ids[key], steps_json=EASY_STEPS,
                    planned_duration_seconds=1800, session_type="easy_run", coros_name="Cadence · Easy run · 30 min")
        for key, (day, status) in days.items()
    ])
    return database, user_id, plan_id, ids


def test_a_check_in_asks_the_coach_with_her_reason_saves_its_change_as_a_check_in_and_updates_the_watch(
        backend_db, monkeypatch, capsys):
    # She says it's a niggle; the coach drops Thursday's run for a lighter restart.
    database, user_id, plan_id, ids = _seeded(backend_db)
    coros_fake = FakeCorosCalendar()
    coros_fake.install(monkeypatch)
    reply = {"no_change": False, "summary": "A lighter restart.", "goal_shift_days": 0, "restart_workouts": [],
             "changes": [change("remove", ids["thu"], "2026-11-26", "2026-11-26")]}
    client = FakeClient(text=json.dumps(reply))

    check_in_id, refusal = check_in.start_check_in(database, user_id, "injury", WEDNESDAY_NOON, limits_exempt=True)
    assert (refusal, bool(check_in_id)) == (None, True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    # The coach heard her reason, once.
    (request,) = client.calls
    content = request["messages"][0]["content"]
    assert "injury" in content
    # A plan without a goal date has no date to move: the coach may only keep it.
    data = json.loads(content.split("<check_in_data>")[1].split("</check_in_data>")[0])
    assert data["check_in"]["allowed_goal_shift_days"] == [0]

    # Saved as a check-in change, replacing (never editing) Thursday's run; the misses stay missed.
    rows = database.execute(
        "SELECT scheduled_date, status FROM workouts WHERE plan_id = ? ORDER BY scheduled_date", (plan_id,))
    assert [(r["scheduled_date"], r["status"]) for r in rows] == [
        ("2026-11-21", "completed"), ("2026-11-23", "missed"), ("2026-11-24", "missed"),
        ("2026-11-26", "replaced"), ("2026-11-28", "planned")]
    adjustments = database.execute("SELECT source, kind, used_ai FROM adjustments WHERE user_id = ?", (user_id,))
    assert [(a["source"], a["kind"], a["used_ai"]) for a in adjustments] == [("check_in", "missed", 1)]

    # The watch now holds only Saturday's run for the coming week, signed in with her stored login.
    assert [str(call["happen_day"]) for call in coros_fake.add_calls] == ["20261128"]
    logins = {(c["email"], c["region"]) for c in coros_fake.login_calls}
    assert logins == {(STORED_COROS["email"], STORED_COROS["region"])}

    # The check-in is done, with this week's runs before and after the change.
    [row] = database.execute("SELECT status, summary_json FROM check_ins WHERE id = ?", (check_in_id,))
    assert row["status"] == "done"
    summary = json.loads(row["summary_json"])
    assert (summary["before"], summary["after"]) == ({"runs": 2, "easyRuns": 2}, {"runs": 1, "easyRuns": 1})

    # The log names who answered and its tokens in one fixed-field line, never her reason or the reply.
    out = capsys.readouterr()
    [call_line] = [line for line in out.out.splitlines() if ": coach call " in line]
    assert re.fullmatch(r".+: coach call \d+ s \(claude claude-opus-5-5, tokens in/out 4200/1900\)", call_line)
    assert "injury" not in out.out + out.err and "lighter restart" not in out.out + out.err


@pytest.mark.parametrize("days, plan_status, expected", [
    # A done run ends the count.
    ([("2026-11-21", "missed"), ("2026-11-23", "completed"), ("2026-11-24", "missed")], "active",
     {"due": False, "missedInARow": 1}),
    # A skipped run, and a past run still planned (a failed night), are passed over.
    ([("2026-11-21", "missed"), ("2026-11-23", "skipped"), ("2026-11-24", "planned")], "active",
     {"due": False, "missedInARow": 1}),
    # Today's own run doesn't count yet.
    ([("2026-11-24", "missed"), ("2026-11-25", "missed")], "active", {"due": False, "missedInARow": 1}),
    # A paused plan never brings it up.
    ([("2026-11-23", "missed"), ("2026-11-24", "missed")], "paused", None),
], ids=["done_ends_it", "skipped_and_planned_passed_over", "today_ignored", "paused"])
def test_missed_runs_in_a_row_count_from_saved_results_before_today(backend_db, days, plan_status, expected):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, status=plan_status)
    database.batch([workout_row(user_id, plan_id, day=day, status=status) for day, status in days])

    assert check_in.check_in_state(database, user_id, WEDNESDAY, WEDNESDAY_NOON) == expected


@pytest.mark.parametrize("outside, expected", [
    (lambda user_id: workout_row(user_id, None, day="2026-11-22", status="completed"), {"due": False, "missedInARow": 1}),
    # A walk from the watch isn't a run: the count goes on.
    (lambda user_id: watch_walk_row(user_id, day="2026-11-22"), {"due": True, "missedInARow": 2}),
], ids=["run", "walk"])
def test_a_run_she_did_outside_the_plan_ends_the_missed_runs_count(backend_db, outside, expected):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    database.batch([workout_row(user_id, plan_id, day="2026-11-20", status="missed"),
                    outside(user_id),
                    workout_row(user_id, plan_id, day="2026-11-23", status="missed")])

    assert check_in.check_in_state(database, user_id, WEDNESDAY, WEDNESDAY_NOON) == expected


def test_a_check_in_asks_nothing_after_a_change_tonight_or_a_new_plan_and_a_failed_reply_saves_nothing(
        backend_db, monkeypatch):
    database, user_id, plan_id, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)

    def started():
        check_in_id, refusal = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)
        assert refusal is None
        return check_in_id

    # The nightly check changed the plan after she started: nothing is asked.
    check_in_id = started()
    adjustment_id = new_id()
    database.execute(
        "INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
        " VALUES (?, ?, ?, 'nightly', 'missed', 'Moved a run.', 1, ?)",
        (adjustment_id, user_id, plan_id, datetime.now(timezone.utc).isoformat(timespec="seconds")))
    client = FakeClient(text="{}")
    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)
    assert (job_status(database, "check_ins", check_in_id), client.calls) == ("failed", [])
    database.execute("DELETE FROM adjustments WHERE id = ?", (adjustment_id,))

    # A failed check-in doesn't use up the misses: she can try again, here onto a plan that was replaced.
    assert check_in.check_in_state(database, user_id, WEDNESDAY, WEDNESDAY_NOON)["due"] is True
    check_in_id = started()
    database.execute("UPDATE plans SET status = 'replaced' WHERE id = ?", (plan_id,))
    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)
    assert (job_status(database, "check_ins", check_in_id), client.calls) == ("failed", [])
    database.execute("UPDATE plans SET status = 'active' WHERE id = ?", (plan_id,))

    # A reply that fails its checks twice saves nothing.
    check_in_id = started()
    client = FakeClient(text="not json")
    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)
    assert (job_status(database, "check_ins", check_in_id), len(client.calls)) == ("failed", 2)
    assert database.execute("SELECT id FROM adjustments") == []
    assert database.execute("SELECT id FROM workouts WHERE status = 'replaced'") == []


def _remove_reply(workout_id, day):
    return json.dumps({"no_change": False, "summary": "A lighter restart.", "goal_shift_days": 0,
                       "restart_workouts": [], "changes": [change("remove", workout_id, day, day)]})


def test_a_check_in_saves_nothing_when_the_nightly_check_changed_the_plan_while_the_coach_was_answering(
        backend_db, monkeypatch):
    # [A1] One change a night: the re-check before the coach's call doesn't cover the minutes the call takes.
    database, user_id, plan_id, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    client = SavesAdjustmentDuringCall(database, user_id, plan_id, "nightly", datetime.now(timezone.utc),
                                      _remove_reply(ids["thu"], "2026-11-26"))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    assert database.execute("SELECT id FROM adjustments WHERE source = 'check_in'") == []
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (ids["thu"],))[0]["status"] == "planned"
    assert job_status(database, "check_ins", check_in_id) == "failed"


def test_a_check_in_saves_nothing_when_the_nightly_check_saves_between_its_last_check_and_its_save(
        backend_db, monkeypatch, capsys):
    # The race the re-check can't close: the night saves just after it, so the guard inside the save refuses.
    database, user_id, plan_id, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    real_week_runs, nightly_saved = check_in._coming_week_runs, []

    def nightly_saves_first(*args):  # the before-week read sits between the re-check and the save
        if not nightly_saved:
            save_adjustment(database, user_id, plan_id, "nightly", datetime.now(timezone.utc))
            nightly_saved.append(True)
        return real_week_runs(*args)

    monkeypatch.setattr(check_in, "_coming_week_runs", nightly_saves_first)
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY,
                          client=FakeClient(text=_remove_reply(ids["thu"], "2026-11-26")))

    assert [a["source"] for a in database.execute("SELECT source FROM adjustments")] == ["nightly"]
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (ids["thu"],))[0]["status"] == "planned"
    assert job_status(database, "check_ins", check_in_id) == "failed"
    assert "the plan changed while the coach answered; nothing was saved" in capsys.readouterr().err


def test_a_check_in_saves_nothing_once_a_pace_change_saved_even_before_that_pace_change_is_marked_done(
        backend_db, monkeypatch):
    # The pace change's save links its adjustment in the same transaction; its 'done' comes later. The link is enough.
    database, user_id, plan_id, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    real_week_runs, pace_saved = check_in._coming_week_runs, []

    def pace_change_saves_first(*args):  # between the check-in's re-check and its save
        if not pace_saved:
            save_pace_change(database, user_id, plan_id, datetime.now(timezone.utc))
            pace_saved.append(True)
        return real_week_runs(*args)

    monkeypatch.setattr(check_in, "_coming_week_runs", pace_change_saves_first)
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY,
                          client=FakeClient(text=_remove_reply(ids["thu"], "2026-11-26")))

    assert database.execute("SELECT id FROM adjustments WHERE source = 'check_in'") == []
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (ids["thu"],))[0]["status"] == "planned"
    assert job_status(database, "check_ins", check_in_id) == "failed"


def test_a_check_in_saves_nothing_when_she_skipped_the_run_it_changes_while_the_coach_was_answering(
        backend_db, monkeypatch, capsys):
    # Her skip is the newer decision: the coach's removal of that run isn't saved over it.
    database, user_id, _, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    client = RunsDuringCall(lambda: database.execute(
        "UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE id = ?", (ids["thu"],)),
        _remove_reply(ids["thu"], "2026-11-26"))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    assert database.execute("SELECT id FROM adjustments WHERE source = 'check_in'") == []
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (ids["thu"],))[0]["status"] == "skipped"
    assert job_status(database, "check_ins", check_in_id) == "failed"
    assert "the plan changed while the coach answered; nothing was saved" in capsys.readouterr().err


def test_a_check_in_saves_nothing_when_a_leg_day_lands_next_to_its_run_while_the_coach_was_answering(
        backend_db, monkeypatch, capsys):
    # The coach moves Saturday's run to Friday while a leg day lands on Saturday: a run next to a leg day.
    database, user_id, plan_id, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    reply = {"no_change": False, "summary": "A lighter restart.", "goal_shift_days": 0, "restart_workouts": [],
             "changes": [change("move", ids["sat"], "2026-11-28", "2026-11-27")]}
    client = RunsDuringCall(lambda: database.batch([strength_workout_row(user_id, plan_id, day="2026-11-28")]),
                            json.dumps(reply))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    assert database.execute("SELECT id FROM adjustments WHERE source = 'check_in'") == []
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (ids["sat"],))[0]["status"] == "planned"
    assert job_status(database, "check_ins", check_in_id) == "failed"
    assert "the plan changed while the coach answered; nothing was saved" in capsys.readouterr().err


@pytest.mark.parametrize("focus, title, status", [
    ("legs", "Leg strength", "failed"),  # a leg day between two restart runs: nothing saved, her edit wins
    ("upper_core", "Upper body & core strength", "done"),  # upper/core next to a run is allowed
], ids=["legs", "upper_core"])
def test_a_check_in_holds_its_restart_runs_off_a_leg_day_she_adds_while_the_coach_was_answering(
        backend_db, monkeypatch, capsys, focus, title, status):
    # The coach adds a restart week (runs Tue 1 and Thu 3 Dec) while she adds a strength day on Wed 2 Dec.
    database, user_id, plan_id, _ = _seeded(backend_db, target_date="2026-12-20")
    _later_runs(database, user_id, plan_id, "2026-11-30", "2026-12-03")
    FakeCorosCalendar().install(monkeypatch)
    restart = [easy_run_workout(date(2026, 12, 1), 3, 15), easy_run_workout(date(2026, 12, 3), 3, 15)]
    client = RunsDuringCall(lambda: database.batch([strength_workout_row(
        user_id, plan_id, day="2026-12-02", focus=focus, title=title)]), _shift_reply(7, *restart))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    assert job_status(database, "check_ins", check_in_id) == status
    [plan] = database.execute("SELECT target_date FROM plans WHERE id = ?", (plan_id,))
    if status == "failed":
        assert database.execute("SELECT id FROM adjustments WHERE source = 'check_in'") == []
        assert plan["target_date"] == "2026-12-20"
        assert "the plan changed while the coach answered; nothing was saved" in capsys.readouterr().err
    else:
        assert plan["target_date"] == "2026-12-27"


def test_a_check_in_whose_restart_save_fails_for_another_reason_reports_that_failure_not_her_edit(
        backend_db, monkeypatch, capsys):
    # Restart runs on Tue 1 and Thu 3 Dec, where later plan runs still sit until the shift moves them: Thursday's is
    # past the coming week the coach read. She edits nothing, but the save fails, so that error is what's reported.
    import sqlite3

    database, user_id, plan_id, _ = _seeded(backend_db, target_date="2026-12-20")
    _later_runs(database, user_id, plan_id, "2026-11-30", "2026-12-03")
    FakeCorosCalendar().install(monkeypatch)
    restart = [easy_run_workout(date(2026, 12, 1), 3, 15), easy_run_workout(date(2026, 12, 3), 3, 15)]
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)
    batch = database.batch

    def save_fails(statements):
        if any(sql.startswith("UPDATE plans SET target_date") for sql, _ in statements):
            raise sqlite3.IntegrityError("the save failed")
        return batch(statements)

    monkeypatch.setattr(database, "batch", save_fails)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=FakeClient(text=_shift_reply(7, *restart)))

    assert job_status(database, "check_ins", check_in_id) == "failed"
    err = capsys.readouterr().err
    assert "failed (IntegrityError); nothing was saved" in err
    assert "the plan changed while the coach answered" not in err


def test_a_check_in_saves_nothing_when_she_paused_while_the_coach_was_answering(backend_db, monkeypatch, capsys):
    # A pause leaves her runs planned, so only re-reading the plan after the answer stops the save.
    database, user_id, plan_id, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    client = RunsDuringCall(lambda: pause_plan(database, plan_id),
        _remove_reply(ids["thu"], "2026-11-26"))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    assert database.execute("SELECT id FROM adjustments WHERE source = 'check_in'") == []
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (ids["thu"],))[0]["status"] == "planned"
    assert job_status(database, "check_ins", check_in_id) == "failed"
    assert "the plan was paused while the coach answered; nothing was saved" in capsys.readouterr().err


@pytest.mark.parametrize("today_activity, saved", [
    (100, False),  # a run from Runna's entry this morning: Wed, Thu, Fri would be three run days in a row
    ("added walk", True),  # a walk she added, started from its entry: COROS records a run, but it's no run day
    ("read fails", True),  # a COROS blip doesn't fail the check-in: asked with her saved days only
], ids=["run_today", "added_walk_today", "coros_read_fails"])
def test_a_check_in_counts_the_run_she_did_today_outside_a_cadence_entry_as_a_run_day(
        backend_db, monkeypatch, capsys, today_activity, saved):
    # The 22:00 check hasn't saved today's run yet, so the check-in reads it from COROS.
    from backend.coros_client import CorosSession

    database, user_id, _, ids = _seeded(backend_db)
    coros_fake = FakeCorosCalendar()
    coros_fake.install(monkeypatch)
    if today_activity == "read fails":
        def coros_down(self, day):
            raise ConnectionError("COROS is down")

        monkeypatch.setattr(CorosSession, "list_activities", coros_down)
    elif today_activity == "added walk":
        add_linked_added_walk(database, coros_fake, user_id, WEDNESDAY)
    else:
        coros_fake.add_activity((WEDNESDAY - melbourne_today()).days, sport_type=today_activity)
    # The coach moves Saturday's run to Friday, next to Thursday's.
    reply = {"no_change": False, "summary": "Moved Saturday's run.", "goal_shift_days": 0, "restart_workouts": [],
             "changes": [change("move", ids["sat"], "2026-11-28", "2026-11-27")]}
    client = FakeClient(text=json.dumps(reply))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    assert job_status(database, "check_ins", check_in_id) == ("done" if saved else "failed")
    assert len(database.execute("SELECT id FROM adjustments WHERE source = 'check_in'")) == int(saved)
    if not saved:  # refused, retried once with the problem
        assert "2026-11-25: three run days in a row" in json.dumps(client.calls[1]["messages"])
    err = capsys.readouterr().err
    assert ("today's COROS runs unread (ConnectionError); asked without them" in err) == (
        today_activity == "read fails")
    assert "COROS is down" not in err


def test_a_check_in_delivered_twice_asks_the_coach_once_and_a_late_failure_never_overwrites_done(
        backend_db, monkeypatch, capsys):
    # AWS can deliver the worker's event twice, even while the first is still asking the coach.
    database, user_id, _, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    def deliver_again():
        check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    client = RunsDuringCall(deliver_again, _remove_reply(ids["thu"], "2026-11-26"))
    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)
    deliver_again()  # and once more after it finished

    assert len(client.calls) == 1
    assert len(database.execute("SELECT id FROM adjustments WHERE source = 'check_in'")) == 1
    assert capsys.readouterr().err.count("already claimed; nothing was asked") == 2
    plan_generation_runs.finish_job(database, "check_ins", check_in_id, "failed", datetime.now(timezone.utc))
    assert job_status(database, "check_ins", check_in_id) == "done"


def test_the_before_and_after_shows_a_change_the_coach_made_past_this_plan_week(backend_db, monkeypatch):
    # [A2] On Wednesday the coach may change Thursday to next Wednesday; dropping next Monday's run is a real
    # change, so the screen must not show the same week before and after.
    database, user_id, plan_id, _ = _seeded(backend_db)
    next_monday = new_id()
    database.batch([workout_row(user_id, plan_id, day="2026-11-30", workout_id=next_monday, steps_json=EASY_STEPS,
                                planned_duration_seconds=1800, session_type="easy_run")])
    FakeCorosCalendar().install(monkeypatch)
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY,
                          client=FakeClient(text=_remove_reply(next_monday, "2026-11-30")))

    latest = check_in.latest_check_in(database, user_id, WEDNESDAY_NOON)
    assert latest["status"] == "done"
    assert latest["before"] != latest["after"]


def test_a_check_in_starts_in_seven_database_trips(backend_db):
    database, user_id, plan_id, _ = _seeded(backend_db)
    counting = CountingDatabase(database)

    check_in_id, refusal = check_in.start_check_in(counting, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    assert refusal is None
    # ending stopped check-ins, the plan with every job's flag, the misses (last check-in, runs outside the plan, the
    # plan's runs), already adjusted today, the insert that returns its id
    assert counting.calls == 7
    assert database.execute("SELECT plan_id, status FROM check_ins WHERE id = ?", (check_in_id,)) == [
        {"plan_id": plan_id, "status": "running"}]


START_REFUSALS = {
    "running": lambda database, user_id, plan_id, ids: check_in.start_check_in(
        database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True),
    "not_due": lambda database, user_id, plan_id, ids: database.execute(
        "UPDATE workouts SET status = 'completed' WHERE id = ?", (ids["tue"],)),
    "adjusted_tonight": lambda database, user_id, plan_id, ids: save_adjustment(
        database, user_id, plan_id, "nightly", WEDNESDAY_NOON - timedelta(hours=1)),
    "plan_building": lambda database, user_id, plan_id, ids: plan_generation_runs.start_run(
        database, user_id, {}, WEDNESDAY_NOON, limits_exempt=True),
    "pace_change_running": lambda database, user_id, plan_id, ids: database.execute(
        "INSERT INTO pace_changes (id, user_id, plan_id, status, progression, created_at, updated_at)"
        " VALUES (?, ?, ?, 'running', 'habit', ?, ?)",
        (new_id(), user_id, plan_id, utc_stamp(WEDNESDAY_NOON), utc_stamp(WEDNESDAY_NOON))),
}
# Each refusal against the one after it: the first one set up wins.
START_REFUSAL_PAIRS = [("running", "plan_building"), ("not_due", "adjusted_tonight"),
                       ("adjusted_tonight", "plan_building"), ("plan_building", "pace_change_running")]


@pytest.mark.parametrize("first, second", START_REFUSAL_PAIRS, ids=[f"{a}-before-{b}" for a, b in START_REFUSAL_PAIRS])
def test_when_two_refusals_hold_a_check_in_gets_the_same_one_as_before(backend_db, first, second):
    # [A2] The shared "which coach job is running" read keeps the check-in's refusal order; nothing new is started.
    database, user_id, plan_id, ids = _seeded(backend_db)
    START_REFUSALS[first](database, user_id, plan_id, ids)
    START_REFUSALS[second](database, user_id, plan_id, ids)
    before = database.execute("SELECT id FROM check_ins")

    assert check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True) == (None, first)
    assert database.execute("SELECT id FROM check_ins") == before


def test_a_check_in_claims_her_place_only_once_it_starts_and_her_fifth_coach_job_in_30_days_is_refused(backend_db):
    database, user_id, _, ids = _seeded(backend_db)
    # A refusal for another reason claims nothing.
    database.execute("UPDATE workouts SET status = 'completed' WHERE id = ?", (ids["tue"],))
    assert check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=False) == (None, "not_due")
    assert usage_kinds(database, user_id) == []
    database.execute("UPDATE workouts SET status = 'missed' WHERE id = ?", (ids["tue"],))

    # Her 4th other coach job in 30 days starts and claims its place; one already running claims nothing more.
    take_places(database, user_id, ("pace_change", "strength_fill", "check_in"), WEDNESDAY_NOON)
    check_in_id, refusal = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=False)
    assert refusal is None
    assert check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=False) == (
        None, "running")
    assert usage_kinds(database, user_id)[-1] == ("check_in", check_in_id)
    assert len(usage_kinds(database, user_id)) == 4

    # A failed check-in still counts: the 5th is refused with the day the oldest leaves the 30 days, nothing saved.
    plan_generation_runs.finish_job(database, "check_ins", check_in_id, "failed", WEDNESDAY_NOON)
    with refused_at_limit("coach_job_limit", "2026-12-22"):
        check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=False)
    assert database.execute("SELECT id FROM check_ins WHERE status = 'running'") == []
    assert len(usage_kinds(database, user_id)) == 4


def test_only_one_of_two_check_ins_started_at_the_same_moment_runs(backend_db, monkeypatch):
    # [A3] Both pass the "already running" read; the insert that returns its id lets only the first row in.
    database, user_id, _, _ = _seeded(backend_db)
    no_job_seen_running(monkeypatch, check_in)
    misses = check_in._missed_runs(database, user_id, read_active_plan(database, user_id)["id"], WEDNESDAY,
                                   WEDNESDAY_NOON)
    monkeypatch.setattr(check_in, "_missed_runs", lambda *args, **kwargs: misses)  # both read before either saved

    first = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)
    second = check_in.start_check_in(database, user_id, "injury", WEDNESDAY_NOON, limits_exempt=True)

    assert (bool(first[0]), first[1], second) == (True, None, (None, "running"))
    assert database.execute("SELECT id FROM check_ins") == [{"id": first[0]}]


def test_a_check_in_stuck_past_the_worker_limit_fails_and_no_longer_blocks_a_new_one(backend_db):
    # [A3] The worker Lambda stopped: after STALE_AFTER a new start goes ahead instead of 'running' forever.
    database, user_id, _, _ = _seeded(backend_db)
    stuck, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)
    database.execute("UPDATE check_ins SET missed_through = '2026-11-01' WHERE id = ?", (stuck,))  # keep it due

    assert check_in.start_check_in(
        database, user_id, "busy", WEDNESDAY_NOON + timedelta(minutes=15), limits_exempt=True) == (None, "running")
    later, refusal = check_in.start_check_in(
        database, user_id, "busy", WEDNESDAY_NOON + check_in.STALE_AFTER + timedelta(minutes=1), limits_exempt=True)

    assert (refusal, bool(later)) == (None, True)
    assert job_status(database, "check_ins", stuck) == "failed"


def test_a_check_in_whose_worker_stopped_after_saving_its_change_refuses_another_start_that_day(backend_db):
    # [A2] The worker saved the change, then the Lambda stopped: its misses count again, but the plan already
    # changed today, so a new start is refused (only the nightly coach's skip rule ignores check-in changes).
    database, user_id, plan_id, _ = _seeded(backend_db)
    stuck, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)
    save_adjustment(database, user_id, plan_id, "check_in", WEDNESDAY_NOON + timedelta(minutes=1))
    later = WEDNESDAY_NOON + check_in.STALE_AFTER + timedelta(minutes=1)

    assert check_in.start_check_in(database, user_id, "busy", later, limits_exempt=True) == (None, "adjusted_tonight")
    assert job_status(database, "check_ins", stuck) == "failed"


def test_a_check_in_whose_worker_stopped_no_longer_hides_the_badge(backend_db):
    # Read-only: the stopped check-in is left for the next start or GET /check-in to mark failed.
    database, user_id, _, _ = _seeded(backend_db)
    check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    assert check_in.check_in_state(database, user_id, WEDNESDAY, WEDNESDAY_NOON)["due"] is False
    assert check_in.check_in_state(database, user_id, WEDNESDAY,
                                   WEDNESDAY_NOON + check_in.STALE_AFTER + timedelta(minutes=1))["due"] is True


def test_a_check_in_whose_summary_fails_after_its_change_is_saved_still_ends_done(backend_db, monkeypatch):
    # The change is saved, so the check-in must use up its misses rather than ask her again.
    database, user_id, _, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    real_week_runs, calls = check_in._coming_week_runs, []

    def fails_after_the_save(*args):
        calls.append(args)
        if len(calls) > 1:  # the "after" read, once the change is saved
            raise ConnectionError("Turso unreachable")
        return real_week_runs(*args)

    monkeypatch.setattr(check_in, "_coming_week_runs", fails_after_the_save)
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY,
                          client=FakeClient(text=_remove_reply(ids["thu"], "2026-11-26")))

    assert job_status(database, "check_ins", check_in_id) == "done"
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (ids["thu"],))[0]["status"] == "replaced"
    assert check_in.check_in_state(database, user_id, WEDNESDAY, WEDNESDAY_NOON)["due"] is False


def test_a_check_in_whose_watch_update_fails_still_ends_done_with_its_change_saved(backend_db, monkeypatch):
    # [A4] The change is saved before the COROS sync; the nightly check puts it on the watch later.
    database, user_id, _, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)

    coros_sync_down(monkeypatch)
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY,
                          client=FakeClient(text=_remove_reply(ids["thu"], "2026-11-26")))

    assert job_status(database, "check_ins", check_in_id) == "done"
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (ids["thu"],))[0]["status"] == "replaced"


def test_a_check_in_that_adds_a_restart_week_moves_the_rest_of_the_plan_and_the_goal_date_a_week_later(
        backend_db, monkeypatch):
    # A 4-week plan from Mon 16 Nov with its goal on Sun 13 Dec. On Wednesday of week 2 the coach eases this
    # week (drops Thursday) and adds one restart week from next Monday with 2 short easy runs.
    database, user_id, plan_id, ids = _seeded(backend_db, weeks_total=4, target_date="2026-12-13")
    later = {"2026-11-30": new_id(), "2026-12-02": new_id(), "2026-12-07": new_id()}
    database.batch([
        *(workout_row(user_id, plan_id, day=day, workout_id=workout_id, steps_json=EASY_STEPS,
                      planned_duration_seconds=1800, session_type="easy_run") for day, workout_id in later.items()),
        plan_week_row(plan_id, 2, title="Build"), plan_week_row(plan_id, 3, title="Steady"),
        plan_week_row(plan_id, 4, title="Race week"),
    ])
    coros_fake = FakeCorosCalendar()
    coros_fake.install(monkeypatch)
    reply = {"no_change": False, "summary": "A lighter restart.", "goal_shift_days": 7,
             "changes": [change("remove", ids["thu"], "2026-11-26", "2026-11-26")],
             "restart_workouts": [easy_run_workout(date(2026, 11, 30), 3, 15),
                                  easy_run_workout(date(2026, 12, 3), 3, 15)]}
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    client = FakeClient(text=json.dumps(reply))
    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    assert job_status(database, "check_ins", check_in_id) == "done"
    # Every run from next Monday moved exactly 7 days (old rows replaced); the restart week holds the coach's runs.
    for day, workout_id in later.items():
        assert database.execute("SELECT status FROM workouts WHERE id = ?", (workout_id,))[0]["status"] == "replaced"
    live = database.execute(
        "SELECT scheduled_date FROM workouts WHERE plan_id = ? AND status = 'planned' ORDER BY scheduled_date",
        (plan_id,))
    assert [row["scheduled_date"] for row in live] == [
        "2026-11-28", "2026-11-30", "2026-12-03", "2026-12-07", "2026-12-09", "2026-12-14"]
    adjustments = database.execute("SELECT source, kind FROM adjustments WHERE plan_id = ?", (plan_id,))
    assert sorted((a["source"], a["kind"]) for a in adjustments) == [("check_in", "missed"), ("check_in", "reschedule")]

    # The goal date and plan length move with it; week names stay with their weeks.
    [plan] = database.execute("SELECT target_date, weeks_total FROM plans WHERE id = ?", (plan_id,))
    assert (plan["target_date"], plan["weeks_total"]) == ("2026-12-20", 5)
    weeks = database.execute("SELECT week, title FROM plan_weeks WHERE plan_id = ? ORDER BY week", (plan_id,))
    assert [(w["week"], w["title"]) for w in weeks] == [
        (2, "Build"), (3, "Restart week"), (4, "Steady"), (5, "Race week")]

    # No gap weeks: every week from this one to the last has at least one run and no more than her 4 run days.
    runs_per_week = {week: 0 for week in range(2, 6)}
    for row in database.execute(
            "SELECT scheduled_date FROM workouts WHERE plan_id = ? AND status IN ('planned', 'completed', 'missed')"
            " AND scheduled_date >= '2026-11-23'", (plan_id,)):
        runs_per_week[plan_week(date(2026, 11, 16), date.fromisoformat(row["scheduled_date"]))] += 1
    assert all(1 <= runs <= 4 for runs in runs_per_week.values()), runs_per_week

    # The watch gets the coming week (Saturday, and Monday's restart run); the screen gets the real new date.
    assert [str(call["happen_day"]) for call in coros_fake.add_calls] == ["20261128", "20261130"]
    # She has no heart-rate values saved: the coach heard so, and the restart run goes on the watch time-only (the
    # moved Saturday run keeps the heart-rate steps it was saved with).
    assert json.loads(tagged_block(client.calls[0]["messages"][0]["content"], "check_in_data"))["heart_rate"] is None
    assert [call["intensity_type"] for call in coros_fake.add_calls] == [2, 0]
    assert coros_fake.add_calls[1]["steps"] == [
        {"name": "Easy walk", "duration_minutes": 5}, {"name": "Easy run", "duration_minutes": 15},
        {"name": "Easy walk", "duration_minutes": 5}]
    latest = check_in.latest_check_in(database, user_id, WEDNESDAY_NOON)
    assert (latest["goalShiftDays"], latest["newTargetDate"]) == (7, "2026-12-20")


def _later_runs(database, user_id, plan_id, *days):
    """Easy 30-min runs still planned on `days`; returns {day: id}."""
    ids = {day: new_id() for day in days}
    database.batch([workout_row(user_id, plan_id, day=day, workout_id=workout_id, steps_json=EASY_STEPS,
                                planned_duration_seconds=1800, session_type="easy_run") for day, workout_id in ids.items()])
    return ids


def _shift_reply(goal_shift_days, *restart_runs):
    return json.dumps({"no_change": True, "summary": "A gentle restart.", "goal_shift_days": goal_shift_days,
                       "changes": [], "restart_workouts": list(restart_runs)})


def _check_in_data(request):
    """The `check_in` facts the coach was sent in one request."""
    content = request["messages"][0]["content"]
    return json.loads(content.split("<check_in_data>")[1].split("</check_in_data>")[0])["check_in"]


@pytest.mark.parametrize("today", [WEDNESDAY, date(2026, 11, 29)], ids=["wednesday", "sunday"])
def test_a_check_in_on_a_plan_with_a_goal_date_offers_restart_weeks_from_the_next_plan_week(
        backend_db, monkeypatch, today):
    # [A5] Wednesday or Sunday of week 2, the restart weeks start next Monday (on Sunday, that's tomorrow); the coach
    # hears the goal shifts allowed, the caps (this week's longest run and its total) and the dates she already
    # skipped there.
    database, user_id, plan_id, _ = _seeded(backend_db, target_date="2026-12-20")
    database.batch([workout_row(user_id, plan_id, day="2026-12-02", status="skipped", skip_reason="too-busy")])
    FakeCorosCalendar().install(monkeypatch)
    client = FakeClient(text=_shift_reply(0))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON + (today - WEDNESDAY),
                                             limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, today, client=client)

    data = _check_in_data(client.calls[0])
    assert data["allowed_goal_shift_days"] == [0, 7, 14]
    assert data["restart_from"] == "2026-11-30"
    assert data["restart_rules"] == {"run_days": 4, "longest_run_min": 30, "week_total_min": 120,
                                     "longest_run_run_min": 30, "week_total_run_min": 120}
    assert data["skipped_dates_in_restart"] == ["2026-12-02"]
    assert "too-busy" not in json.dumps(data)  # a skip's reason never reaches the restart facts


def test_restart_runs_are_capped_at_her_shortest_planned_run_when_this_week_has_no_planned_minutes(
        backend_db, monkeypatch):
    # This week's two misses carry no minutes: the caps fall back to her shortest run in the plan, never to none,
    # so a restart week holds about one such run.
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, target_date="2026-12-20")
    database.batch([
        workout_row(user_id, plan_id, day="2026-11-23", status="missed"),
        workout_row(user_id, plan_id, day="2026-11-24", status="missed"),
        workout_row(user_id, plan_id, day="2026-12-01", steps_json=json.dumps(easy_run_steps(25)), planned_duration_seconds=1500,
                    session_type="easy_run"),
        workout_row(user_id, plan_id, day="2026-12-03", steps_json=json.dumps(easy_run_steps(40)), planned_duration_seconds=2400,
                    session_type="easy_run"),
    ])
    FakeCorosCalendar().install(monkeypatch)
    client = FakeClient(text=_shift_reply(0))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    assert _check_in_data(client.calls[0])["restart_rules"] == {"run_days": 4, "longest_run_min": 25,
                                                               "week_total_min": 25, "longest_run_run_min": 25,
                                                               "week_total_run_min": 25}


# This week (Mon 23 to Sun 29 Nov) holds three 30-min runs: Wed and Thu missed, Sat planned. As a Wednesday start's
# week 1 it's short, 3 of her 4 run days, so the restart weeks rise from it as a full week (90 + one more 30-min run);
# a Monday start's week 1, or week 2 of a plan from the Wednesday before, is a full week of 90. The longest run's cap
# is 30 either way.
@pytest.mark.parametrize("start_date, first_day, total", [
    ("2026-11-23", "2026-11-25", 120),
], ids=["wednesday_start"])
def test_restart_weeks_rise_from_a_short_week_1_counted_as_a_full_week(backend_db, monkeypatch, start_date, first_day,
                                                                      total):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, start_date=start_date, first_day=first_day,
                                           target_date="2026-12-27")
    store_login(database, user_id, "coros", STORED_COROS)
    database.batch([workout_row(user_id, plan_id, day=day, status=status, steps_json=EASY_STEPS,
                                planned_duration_seconds=1800, session_type="easy_run")
                    for day, status in (("2026-11-25", "missed"), ("2026-11-26", "missed"),
                                        ("2026-11-28", "planned"))])
    FakeCorosCalendar().install(monkeypatch)
    client = FakeClient(text=_shift_reply(0))
    friday = date(2026, 11, 27)
    check_in_id, refusal = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON + (friday - WEDNESDAY),
                                                   limits_exempt=True)
    assert refusal is None

    check_in.run_check_in(database, CREDS, check_in_id, friday, client=client)

    assert _check_in_data(client.calls[0])["restart_rules"] == {"run_days": 4, "longest_run_min": 30,
                                                               "week_total_min": total, "longest_run_run_min": 30,
                                                               "week_total_run_min": total}


def test_a_check_in_that_adds_two_restart_weeks_moves_every_later_week_and_its_name_two_weeks_on(
        backend_db, monkeypatch):
    # [A6] Shift 14 with names saved for every later week: each name moves 2 weeks (a clash-prone renumber), two
    # "Restart week" rows go in, and the goal date and plan length move by 2 weeks. Each restart week's 50 min is
    # within the 60 those weeks had planned.
    database, user_id, plan_id, _ = _seeded(backend_db, weeks_total=5, target_date="2026-12-20")
    moved = _later_runs(database, user_id, plan_id, "2026-11-30", "2026-12-02", "2026-12-07", "2026-12-09",
                        "2026-12-14")
    database.batch([plan_week_row(plan_id, week, title=title)
                    for week, title in ((2, "Build"), (3, "Steady"), (4, "Peak"), (5, "Race week"))])
    FakeCorosCalendar().install(monkeypatch)
    restart = [easy_run_workout(date(2026, 11, 30), 3, 15), easy_run_workout(date(2026, 12, 3), 3, 15),
               easy_run_workout(date(2026, 12, 8), 4, 15), easy_run_workout(date(2026, 12, 10), 4, 15)]
    check_in_id, _ = check_in.start_check_in(database, user_id, "low-energy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=FakeClient(text=_shift_reply(14, *restart)))

    assert job_status(database, "check_ins", check_in_id) == "done"
    live = [row["scheduled_date"] for row in database.execute(
        "SELECT scheduled_date FROM workouts WHERE plan_id = ? AND status = 'planned' AND scheduled_date >= ?"
        " ORDER BY scheduled_date", (plan_id, "2026-11-30"))]
    assert live == ["2026-11-30", "2026-12-03", "2026-12-08", "2026-12-10",
                    "2026-12-14", "2026-12-16", "2026-12-21", "2026-12-23", "2026-12-28"]
    assert all(database.execute("SELECT status FROM workouts WHERE id = ?", (workout_id,))[0]["status"] == "replaced"
               for workout_id in moved.values())
    weeks = database.execute("SELECT week, title FROM plan_weeks WHERE plan_id = ? ORDER BY week", (plan_id,))
    assert [(w["week"], w["title"]) for w in weeks] == [
        (2, "Build"), (3, "Restart week"), (4, "Restart week"), (5, "Steady"), (6, "Peak"), (7, "Race week")]
    [plan] = database.execute("SELECT target_date, weeks_total FROM plans WHERE id = ?", (plan_id,))
    assert (plan["target_date"], plan["weeks_total"]) == ("2027-01-03", 7)
    latest = check_in.latest_check_in(database, user_id, WEDNESDAY_NOON)
    assert (latest["goalShiftDays"], latest["newTargetDate"]) == (14, "2027-01-03")


def test_the_week_a_restart_week_adds_at_the_end_gets_her_strength_day_off_the_runs_moved_into_it(
        backend_db, monkeypatch):
    # One strength day a week; a 1-week shift moves Mon 7 Dec's run to Mon 14 Dec, in the added week (14-20 Dec).
    # Its strength day goes on the first free day, Tue 15, upper body (a leg day can't sit next to the moved run),
    # copying her saved upper/core workout: no strength coach call.
    database, user_id, plan_id, _ = _seeded(backend_db, weeks_total=4, target_date="2026-12-13",
                                            strength_days_per_week=1)
    _later_runs(database, user_id, plan_id, "2026-11-30", "2026-12-02", "2026-12-07")
    database.batch([strength_workout_row(user_id, plan_id, day="2026-11-17", focus="upper_core",
                                         title="Upper body & core strength", steps_json="upper saved", status="completed")])
    FakeCorosCalendar().install(monkeypatch)
    client = FakeClient(text=_shift_reply(7, easy_run_workout(date(2026, 11, 30), 3, 15),
                                          easy_run_workout(date(2026, 12, 3), 3, 15)))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    assert job_status(database, "check_ins", check_in_id) == "done"
    added = database.execute("SELECT scheduled_date, session_type, status, steps_json FROM workouts"
                             " WHERE type = 'strength' AND plan_id = ? AND scheduled_date >= '2026-12-14'", (plan_id,))
    assert [tuple(row.values()) for row in added] == [("2026-12-15", "upper_core", "planned", "upper saved")]
    assert len(client.calls) == 1


@pytest.mark.parametrize("fill_starts", [True, False], ids=["fill_job_started", "fill_job_cannot_start"])
def test_an_added_week_strength_day_with_no_workout_to_copy_starts_the_fill_job_and_the_check_in_ends_done(
        backend_db, monkeypatch, capsys, fill_starts):
    # No upper/core workout saved to copy: the added week's strength day gets its exercises from the fill job's own
    # run, never in this one. The shift is saved and the check-in ends done even when that job can't start (the day
    # then waits for --strength-only).
    database, user_id, plan_id, _ = _seeded(backend_db, weeks_total=4, target_date="2026-12-13",
                                            strength_days_per_week=1)
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, WEDNESDAY_NOON)
    _later_runs(database, user_id, plan_id, "2026-11-30", "2026-12-02", "2026-12-07")
    FakeCorosCalendar().install(monkeypatch)
    client = FakeClient(texts=[_shift_reply(7, easy_run_workout(date(2026, 11, 30), 3, 15),
                                            easy_run_workout(date(2026, 12, 3), 3, 15))])
    fills = []

    def start_fill(id_):
        if not fill_starts:
            raise ConnectionError("lambda unreachable")
        fills.append(id_)

    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client, start_strength_fill=start_fill)

    assert job_status(database, "check_ins", check_in_id) == "done"
    assert read_active_plan(database, user_id)["target_date"] == "2026-12-20"
    added = database.execute("SELECT scheduled_date, steps_json FROM workouts WHERE type = 'strength' AND plan_id = ?"
                             " AND scheduled_date >= '2026-12-14'", (plan_id,))
    assert [(row["scheduled_date"], row["steps_json"]) for row in added] == [("2026-12-15", None)]
    assert len(client.calls) == 1  # the check-in's coach only
    assert fills == ([plan_id] if fill_starts else [])
    err = capsys.readouterr().err
    assert ("--strength-only fills them" in err) is not fill_starts
    assert "busy" not in err


def test_a_restart_week_never_moves_a_run_onto_a_day_she_already_skipped(backend_db, monkeypatch):
    # [A7] She skipped Mon 7 Dec ahead of time. A 1-week shift moves Mon 30 Nov's run 7 days on: it must not land
    # on the day she said she can't run (the skip sheet told her it's off the watch). Thu 3 Dec's run moves to
    # Thu 10, so the restart week holds the 60 min it had planned.
    database, user_id, plan_id, _ = _seeded(backend_db, target_date="2026-12-20")
    _later_runs(database, user_id, plan_id, "2026-11-30", "2026-12-03")
    database.batch([workout_row(user_id, plan_id, day="2026-12-07", status="skipped", skip_reason="too-busy",
                                steps_json=EASY_STEPS, planned_duration_seconds=1800, session_type="easy_run")])
    FakeCorosCalendar().install(monkeypatch)
    restart = [easy_run_workout(date(2026, 12, 1), 3, 15), easy_run_workout(date(2026, 12, 3), 3, 15)]
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=FakeClient(text=_shift_reply(7, *restart)))

    assert job_status(database, "check_ins", check_in_id) == "done"
    assert database.execute(
        "SELECT id FROM workouts WHERE plan_id = ? AND scheduled_date = '2026-12-07' AND status = 'planned'",
        (plan_id,)) == []


def test_a_run_she_skipped_today_is_made_up_once_by_that_nights_coach_never_by_the_check_in_too(
        backend_db, monkeypatch):
    # Mon and Tue missed; on Wed she skips today's run (too busy) and answers the check-in. A move leaves today's
    # skipped row skipped, so if the check-in could move it too, that night's coach (flagged by the skip) would be
    # offered the same row again and she'd get two make-up runs.
    from backend import plan_adjustment
    from backend.workout_comparison import DayComparison
    from tests.support.frozen_clock import frozen_datetime

    database, user_id, plan_id, _ = _seeded(backend_db)
    skipped_today = new_id()
    database.batch([workout_row(user_id, plan_id, day="2026-11-25", status="skipped", skip_reason="too-busy",
                                workout_id=skipped_today, steps_json=EASY_STEPS, planned_duration_seconds=1800,
                                session_type="easy_run")])
    FakeCorosCalendar().install(monkeypatch)
    monkeypatch.setattr(check_in, "datetime", frozen_datetime(WEDNESDAY_NOON))

    def move_to(day, **check_in_fields):
        return json.dumps({"no_change": False, "summary": "Made up the skipped run.", **check_in_fields,
                           "changes": [change("move", skipped_today, "2026-11-25", day, kind="skip")]})

    check_in_client = FakeClient(text=move_to("2026-11-29", goal_shift_days=0, restart_workouts=[]))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY_NOON, limits_exempt=True)
    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=check_in_client)

    # The check-in hears today's skip as background it can't change, and a move of it is refused.
    data = json.loads(tagged_block(check_in_client.calls[0]["messages"][0]["content"], "check_in_data"))
    assert data["today_outcomes"] == []
    assert ("2026-11-25", "too-busy") in [(run["date"], run["reason"]) for run in data["skipped_runs"]]
    assert "not a workout in the coming week" in json.dumps(check_in_client.calls[1]["messages"])
    assert job_status(database, "check_ins", check_in_id) == "failed"

    # That night's coach makes it up, once, in its own plan week (a move into next week would add time to it).
    outcome = plan_adjustment.adjust_tonight(
        database, CREDS, user_id, WEDNESDAY, DayComparison([], []), client=FakeClient(text=move_to("2026-11-29")),
        now=datetime(2026, 11, 25, 11, 0, tzinfo=timezone.utc), limits_exempt=True)
    assert (outcome.ok, outcome.status) == (True, "ok"), outcome
    made_up = database.execute(
        "SELECT scheduled_date FROM workouts WHERE plan_id = ? AND adjustment_id IS NOT NULL AND status = 'planned'",
        (plan_id,))
    assert [row["scheduled_date"] for row in made_up] == ["2026-11-29"]
