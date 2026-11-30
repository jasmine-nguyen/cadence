"""The missed-runs check-in (`backend/check_in.py`): the background worker that asks the coach with her reason.

Seam: `start_check_in(database, user_id, reason, today, now)` records a running check-in, then
`run_check_in(database, secrets, check_in_id, today, client=...)` does the work. Only the system boundaries are
faked: the Claude client, coros-mcp and Turso. The addresses the app calls are covered in tests/test_app_api.py.
"""

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from backend import check_in
from tests.support.core_rows import new_id, seed_user_with_plan, workout_row
from tests.support.fake_claude_client import FakeClient
from tests.support.fake_coros_api import COROS_CREDS, FakeCorosCalendar, easy_run_steps
from tests.support.plan_replies import change

CREDS = dict(COROS_CREDS, CLAUDE_API_KEY="sk-test-not-real")
# Wednesday 25 Nov, plan week 2 (the plan starts Mon 16 Nov); 12:00 in Melbourne.
WEDNESDAY = date(2026, 11, 25)
WEDNESDAY_NOON = datetime(2026, 11, 25, 1, 0, tzinfo=timezone.utc)
EASY_STEPS = json.dumps(easy_run_steps(30))


def _seeded(backend_db):
    """Saturday done, Monday and Tuesday missed, Thursday and Saturday still planned."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    days = {"sat_done": ("2026-11-21", "done"), "mon": ("2026-11-23", "missed"), "tue": ("2026-11-24", "missed"),
            "thu": ("2026-11-26", "planned"), "sat": ("2026-11-28", "planned")}
    ids = {key: new_id() for key in days}
    database.batch([
        workout_row(user_id, plan_id, day=day, status=status, workout_id=ids[key], steps_json=EASY_STEPS,
                    planned_duration_s=1800, session_type="easy_run", coros_name="Cadence · Easy run · 30 min")
        for key, (day, status) in days.items()
    ])
    return database, user_id, plan_id, ids


def test_a_check_in_asks_the_coach_with_her_reason_saves_its_change_as_a_check_in_and_updates_the_watch(
        backend_db, monkeypatch):
    # She says it's a niggle; the coach drops Thursday's run for a lighter restart.
    database, user_id, plan_id, ids = _seeded(backend_db)
    coros_fake = FakeCorosCalendar()
    coros_fake.install(monkeypatch)
    reply = {"no_change": False, "summary": "A lighter restart.", "goal_shift_days": 0, "restart_workouts": [],
             "changes": [change("remove", ids["thu"], "2026-11-26", "2026-11-26")]}
    client = FakeClient(text=json.dumps(reply))

    check_in_id, refusal = check_in.start_check_in(database, user_id, "injury", WEDNESDAY, WEDNESDAY_NOON)
    assert (refusal, bool(check_in_id)) == (None, True)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    # The coach heard her reason, once.
    (request,) = client.calls
    assert "injury" in request["messages"][0]["content"]

    # Saved as a check-in change, replacing (never editing) Thursday's run; the misses stay missed.
    rows = database.execute(
        "SELECT scheduled_date, status FROM workouts WHERE plan_id = ? ORDER BY scheduled_date", (plan_id,))
    assert [(r["scheduled_date"], r["status"]) for r in rows] == [
        ("2026-11-21", "done"), ("2026-11-23", "missed"), ("2026-11-24", "missed"),
        ("2026-11-26", "replaced"), ("2026-11-28", "planned")]
    adjustments = database.execute("SELECT source, kind, used_ai FROM adjustments WHERE user_id = ?", (user_id,))
    assert [(a["source"], a["kind"], a["used_ai"]) for a in adjustments] == [("check_in", "missed", 1)]

    # The watch now holds only Saturday's run for the coming week.
    assert [str(call["happen_day"]) for call in coros_fake.add_calls] == ["20261128"]

    # The check-in is done, with this week's runs before and after the change.
    [row] = database.execute("SELECT status, summary_json FROM check_ins WHERE id = ?", (check_in_id,))
    assert row["status"] == "done"
    summary = json.loads(row["summary_json"])
    assert summary["before"] != summary["after"]


@pytest.mark.parametrize("days, plan_status, expected", [
    ([("2026-11-21", "done"), ("2026-11-23", "missed"), ("2026-11-24", "missed")], "active",
     {"due": True, "missedInARow": 2}),
    # A done run ends the count.
    ([("2026-11-21", "missed"), ("2026-11-23", "done"), ("2026-11-24", "missed")], "active",
     {"due": False, "missedInARow": 1}),
    # A skipped run, and a past run still planned (a failed night), are passed over.
    ([("2026-11-21", "missed"), ("2026-11-23", "skipped"), ("2026-11-24", "planned")], "active",
     {"due": False, "missedInARow": 1}),
    # Today's own run doesn't count yet.
    ([("2026-11-24", "missed"), ("2026-11-25", "missed")], "active", {"due": False, "missedInARow": 1}),
    # A paused plan never brings it up.
    ([("2026-11-23", "missed"), ("2026-11-24", "missed")], "paused", None),
], ids=["two_missed", "done_ends_it", "skipped_and_planned_passed_over", "today_ignored", "paused"])
def test_missed_runs_in_a_row_count_from_saved_results_before_today(backend_db, days, plan_status, expected):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, status=plan_status)
    database.batch([workout_row(user_id, plan_id, day=day, status=status) for day, status in days])

    assert check_in.check_in_state(database, user_id, WEDNESDAY) == expected


def test_a_check_in_asks_nothing_after_a_change_tonight_or_a_new_plan_and_a_failed_reply_saves_nothing(
        backend_db, monkeypatch):
    database, user_id, plan_id, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)

    def started():
        check_in_id, refusal = check_in.start_check_in(database, user_id, "busy", WEDNESDAY, WEDNESDAY_NOON)
        assert refusal is None
        return check_in_id

    def status(check_in_id):
        return database.execute("SELECT status FROM check_ins WHERE id = ?", (check_in_id,))[0]["status"]

    # The nightly check changed the plan after she started: nothing is asked.
    check_in_id = started()
    adjustment_id = new_id()
    database.execute(
        "INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
        " VALUES (?, ?, ?, 'nightly', 'missed', 'Moved a run.', 1, ?)",
        (adjustment_id, user_id, plan_id, datetime.now(timezone.utc).isoformat(timespec="seconds")))
    client = FakeClient(text="{}")
    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)
    assert (status(check_in_id), client.calls) == ("failed", [])
    database.execute("DELETE FROM adjustments WHERE id = ?", (adjustment_id,))

    # A failed check-in doesn't use up the misses: she can try again, here onto a plan that was replaced.
    assert check_in.check_in_state(database, user_id, WEDNESDAY)["due"] is True
    check_in_id = started()
    database.execute("UPDATE plans SET status = 'replaced' WHERE id = ?", (plan_id,))
    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)
    assert (status(check_in_id), client.calls) == ("failed", [])
    database.execute("UPDATE plans SET status = 'active' WHERE id = ?", (plan_id,))

    # A reply that fails its checks twice saves nothing.
    check_in_id = started()
    client = FakeClient(text="not json")
    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)
    assert (status(check_in_id), len(client.calls)) == ("failed", 2)
    assert database.execute("SELECT id FROM adjustments") == []
    assert database.execute("SELECT id FROM workouts WHERE status = 'replaced'") == []


def _remove_reply(workout_id, day):
    return json.dumps({"no_change": False, "summary": "A lighter restart.", "goal_shift_days": 0,
                       "restart_workouts": [], "changes": [change("remove", workout_id, day, day)]})


def _status(database, check_in_id):
    return database.execute("SELECT status FROM check_ins WHERE id = ?", (check_in_id,))[0]["status"]


class _NightlyChangesThePlanDuringTheCall(FakeClient):
    """The coach takes minutes to answer; the nightly check saves its own change meanwhile."""

    def __init__(self, database, user_id, plan_id, text):
        super().__init__(text=text)
        self._database, self._user_id, self._plan_id = database, user_id, plan_id

    def _create(self, **kwargs):
        self._database.execute(
            "INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
            " VALUES (?, ?, ?, 'nightly', 'missed', 'Moved a run.', 1, ?)",
            (new_id(), self._user_id, self._plan_id, datetime.now(timezone.utc).isoformat(timespec="seconds")))
        return super()._create(**kwargs)


def test_a_check_in_saves_nothing_when_the_nightly_check_changed_the_plan_while_the_coach_was_answering(
        backend_db, monkeypatch):
    # [A1] One change a night: the re-check before the coach's call doesn't cover the minutes the call takes.
    database, user_id, plan_id, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    client = _NightlyChangesThePlanDuringTheCall(database, user_id, plan_id, _remove_reply(ids["thu"], "2026-11-26"))
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY, WEDNESDAY_NOON)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY, client=client)

    assert database.execute("SELECT id FROM adjustments WHERE source = 'check_in'") == []
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (ids["thu"],))[0]["status"] == "planned"
    assert _status(database, check_in_id) == "failed"


def test_the_before_and_after_shows_a_change_the_coach_made_past_this_plan_week(backend_db, monkeypatch):
    # [A2] On Wednesday the coach may change Thursday to next Wednesday; dropping next Monday's run is a real
    # change, so the screen must not show the same week before and after.
    database, user_id, plan_id, _ = _seeded(backend_db)
    next_monday = new_id()
    database.batch([workout_row(user_id, plan_id, day="2026-11-30", workout_id=next_monday, steps_json=EASY_STEPS,
                                planned_duration_s=1800, session_type="easy_run")])
    FakeCorosCalendar().install(monkeypatch)
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY, WEDNESDAY_NOON)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY,
                          client=FakeClient(text=_remove_reply(next_monday, "2026-11-30")))

    latest = check_in.latest_check_in(database, user_id, WEDNESDAY_NOON)
    assert latest["status"] == "done"
    assert latest["before"] != latest["after"]


def test_a_check_in_stuck_past_the_worker_limit_fails_and_no_longer_blocks_a_new_one(backend_db):
    # [A3] The worker Lambda stopped: after STALE_AFTER a new start goes ahead instead of 'running' forever.
    database, user_id, _, _ = _seeded(backend_db)
    stuck, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY, WEDNESDAY_NOON)
    database.execute("UPDATE check_ins SET missed_through = '2026-11-01' WHERE id = ?", (stuck,))  # keep it due

    assert check_in.start_check_in(database, user_id, "busy", WEDNESDAY,
                                   WEDNESDAY_NOON + timedelta(minutes=15)) == (None, "running")
    later, refusal = check_in.start_check_in(database, user_id, "busy", WEDNESDAY,
                                             WEDNESDAY_NOON + check_in.STALE_AFTER + timedelta(minutes=1))

    assert (refusal, bool(later)) == (None, True)
    assert _status(database, stuck) == "failed"


def test_a_check_in_whose_watch_update_fails_still_ends_done_with_its_change_saved(backend_db, monkeypatch):
    # [A4] The change is saved before the COROS sync; the nightly check puts it on the watch later.
    from backend import calendar_sync

    database, user_id, _, ids = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)

    def coros_down(*args, **kwargs):
        raise ConnectionError("teamapi.coros.com unreachable")

    monkeypatch.setattr(calendar_sync, "sync_calendar", coros_down)
    check_in_id, _ = check_in.start_check_in(database, user_id, "busy", WEDNESDAY, WEDNESDAY_NOON)

    check_in.run_check_in(database, CREDS, check_in_id, WEDNESDAY,
                          client=FakeClient(text=_remove_reply(ids["thu"], "2026-11-26")))

    assert _status(database, check_in_id) == "done"
    assert database.execute("SELECT status FROM workouts WHERE id = ?", (ids["thu"],))[0]["status"] == "replaced"
