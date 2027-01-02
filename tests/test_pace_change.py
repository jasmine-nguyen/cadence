"""Changing a plan's pace midway (`backend/pace_change.py`): the background re-plan at a new progression and run cap.

Seam: `start_pace_change(database, user_id, progression, max_run_min, now)` records a running pace change,
then `run_pace_change(database, secrets, pace_change_id, today, client=...)` asks the coach and saves its weeks.
Only the system boundaries are faked: the Claude client and coros-mcp. The app's addresses are covered in
tests/test_app_api.py.
"""

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from backend import pace_change, plan_generation_runs
from backend.exercise_catalog import refresh_exercise_catalog
from backend.planned_workouts import read_active_plan
from backend.strength_generation import to_speediance_plan
from tests.support.account_logins import STORED_COROS, store_login
from tests.support.coach_jobs import (
    COACH_JOB_SECRET as CREDS, WEDNESDAY, WEDNESDAY_NOON, job_status, no_job_seen_running, pause_plan,
)
from tests.support.core_rows import (
    new_id, running_check_in_row, save_adjustment, seed_user_with_plan, strength_workout_row, workout_row,
)
from tests.support.fake_claude_client import FakeClient, RunsDuringCall
from tests.support.fake_coros_api import FakeCorosCalendar, easy_run_steps
from tests.support.coach_usage import refused_at_limit, take_places, usage_kinds
from tests.support.database import CountingDatabase
from tests.support.plan_replies import pace_change_reply, run_days
from tests.support.strength_replies import LIBRARY, OWNED, sample_upper_core_reply

THIS_WEEK = run_days(date(2026, 11, 23))
OLD_WEEKS_AHEAD = run_days(date(2026, 11, 30)) + run_days(date(2026, 12, 7))


def _seeded(backend_db, target_date="2026-12-13"):
    """A balanced 4-week plan to Sun 13 Dec (its goal date unless `target_date` says otherwise) with no run cap: 4 runs
    a week of 30 running minutes (this week's Monday done), one upper-body strength day on Tue 1 Dec; her COROS login
    is stored."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, weeks_total=4, target_date=target_date,
                                           progression="balanced", strength_days_per_week=1)
    store_login(database, user_id, "coros", STORED_COROS)
    ids = {day: new_id() for day in THIS_WEEK + OLD_WEEKS_AHEAD}
    database.batch([
        workout_row(user_id, plan_id, day=day, workout_id=ids[day], status="completed" if day == THIS_WEEK[0] else "planned",
                    steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800, session_type="easy_run",
                    coros_name="Cadence · Easy run · 30 min")
        for day in THIS_WEEK + OLD_WEEKS_AHEAD
    ])
    strength_id = new_id()
    database.batch([strength_workout_row(user_id, plan_id, day="2026-12-01", focus="upper_core",
                                         title="Upper body & core strength", strength_id=strength_id)])
    return database, user_id, plan_id, ids, strength_id


def _gentler_reply(shift: int = 7) -> dict:
    """Go gently under a 40-min cap: 25 running minutes a run (35 min with the walks), so weeks 3-4 (and the weeks
    `shift` adds) hold at 100 running minutes after this week's 120; by default the goal date moves one week later
    to Sun 20 Dec."""
    return pace_change_reply(shift=shift)


def test_a_pace_change_re_plans_the_weeks_from_next_monday_moves_the_goal_date_and_updates_the_watch(
        backend_db, monkeypatch):
    # She switches a balanced plan to Go gently with a 40-min cap; the slower pace needs one more week.
    database, user_id, plan_id, ids, strength_id = _seeded(backend_db)
    coros_fake = FakeCorosCalendar()
    coros_fake.install(monkeypatch)
    client = FakeClient(text=json.dumps(_gentler_reply()))

    pace_change_id, refusal = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                            limits_exempt=True)
    assert (refusal, bool(pace_change_id)) == (None, True)
    assert pace_change.latest_pace_change(database, user_id, WEDNESDAY_NOON)["status"] == "running"

    pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY, client=client)

    assert len(client.calls) == 1
    # One AI change from the app, linked from the pace change.
    [adjustment] = database.execute("SELECT id, source, kind, used_ai FROM adjustments WHERE user_id = ?", (user_id,))
    assert (adjustment["source"], adjustment["kind"], adjustment["used_ai"]) == ("app_edit", "reschedule", 1)
    [record] = database.execute("SELECT status, adjustment_id FROM pace_changes WHERE id = ?", (pace_change_id,))
    assert (record["status"], record["adjustment_id"]) == ("done", adjustment["id"])

    # This week never changes; every old run from Monday is replaced (never edited) by the coach's new weeks.
    rows = database.execute("SELECT id, scheduled_date, status, adjustment_id FROM run_workouts WHERE plan_id = ?",
                            (plan_id,))
    assert {(r["scheduled_date"], r["status"]) for r in rows if r["id"] in (ids[d] for d in THIS_WEEK)} == {
        (THIS_WEEK[0], "completed"), *((day, "planned") for day in THIS_WEEK[1:])}
    assert {ids[day] for day in OLD_WEEKS_AHEAD} == {r["id"] for r in rows if r["status"] == "replaced"}
    new_runs = [r for r in rows if r["id"] not in ids.values()]
    assert sorted(r["scheduled_date"] for r in new_runs) == (
        OLD_WEEKS_AHEAD + run_days(date(2026, 12, 14)))
    assert {(r["status"], r["adjustment_id"]) for r in new_runs} == {("planned", adjustment["id"])}

    # The plan now runs at the new pace and cap, one week longer, with the coach's week names.
    [plan] = database.execute("SELECT progression, max_run_min, target_date, weeks_total FROM plans WHERE id = ?",
                              (plan_id,))
    assert dict(plan) == {"progression": "habit", "max_run_min": 40, "target_date": "2026-12-20", "weeks_total": 5}
    titles = database.execute("SELECT week, title FROM plan_weeks WHERE plan_id = ? ORDER BY week", (plan_id,))
    assert [(w["week"], w["title"]) for w in titles if w["week"] >= 3] == [
        (3, "Gentle week 3"), (4, "Gentle week 4"), (5, "Gentle week 5")]

    # Strength days stay where they were.
    [strength] = database.execute("SELECT scheduled_date, status FROM workouts WHERE type = 'strength' AND id = ?", (strength_id,))
    assert (strength["scheduled_date"], strength["status"]) == ("2026-12-01", "planned")

    # The watch holds the coming week's runs: this week's rest, then the new Monday and Wednesday.
    assert sorted(str(call["happen_day"]) for call in coros_fake.add_calls) == [
        "20261127", "20261129", "20261130", "20261202"]

    latest = pace_change.latest_pace_change(database, user_id, WEDNESDAY_NOON)
    assert {key: latest.get(key) for key in ("status", "progression", "maxRunMin", "goalShiftDays", "newTargetDate")} \
        == {"status": "done", "progression": "habit", "maxRunMin": 40, "goalShiftDays": 7,
            "newTargetDate": "2026-12-20"}


# A week the goal-date move adds gets her strength days a week, like every other plan week: a copy of the plan's
# workout of its focus at her session length when there is one (no paid call), else the exercise-writing job starts
# on its own run (its own time, not what's left of the coach call's).
@pytest.mark.parametrize("saved_workout", [True, False], ids=["copied", "left_for_the_fill_job"])
def test_a_pace_change_that_moves_the_goal_date_gives_the_added_week_her_strength_days_with_a_workout(
        backend_db, monkeypatch, saved_workout):
    database, user_id, plan_id, ids, strength_id = _seeded(backend_db)
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, WEDNESDAY_NOON)
    upper_workout = json.dumps(to_speediance_plan(sample_upper_core_reply()))
    if saved_workout:
        database.execute("UPDATE workouts SET steps_json = ? WHERE type = 'strength' AND id = ?", (upper_workout, strength_id))
    FakeCorosCalendar().install(monkeypatch)
    client = FakeClient(texts=[json.dumps(_gentler_reply())])
    fills = []

    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=True)
    pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY, client=client,
                                start_strength_fill=fills.append)

    assert job_status(database, "pace_changes", pace_change_id) == "done"
    # The added week (Mon 14 to Sun 20 Dec) runs Mon, Wed, Fri and Sun: its one strength day goes on the first free
    # day, upper body (a leg day can't sit next to a run).
    added = database.execute(
        "SELECT scheduled_date, session_type, title, status, steps_json FROM workouts"
        " WHERE type = 'strength' AND plan_id = ? AND scheduled_date BETWEEN '2026-12-14' AND '2026-12-20'", (plan_id,))
    assert [(r["scheduled_date"], r["session_type"], r["title"], r["status"]) for r in added] == [
        ("2026-12-15", "upper_core", "Upper body & core strength", "planned")]
    assert len(client.calls) == 1  # the pace change only: no strength call in this run
    if saved_workout:
        assert (added[0]["steps_json"], fills) == (upper_workout, [])
    else:
        assert (added[0]["steps_json"], fills) == (None, [plan_id])


def _nothing_saved(database, plan_id, ids):
    """The plan as seeded: no adjustment, every old run still planned (or done), still balanced with no cap."""
    assert database.execute("SELECT id FROM adjustments") == []
    rows = database.execute("SELECT id, status FROM run_workouts WHERE plan_id = ?", (plan_id,))
    assert {r["id"] for r in rows} == set(ids.values())
    [plan] = database.execute("SELECT progression, max_run_min, target_date FROM plans WHERE id = ?", (plan_id,))
    assert dict(plan) == {"progression": "balanced", "max_run_min": None, "target_date": "2026-12-13"}


REFUSALS = {
    "unchanged": lambda database, user_id, plan_id: None,  # asked for the plan's own pace below
    "pace_change_running": lambda database, user_id, plan_id: pace_change.start_pace_change(
        database, user_id, "goal_date", None, WEDNESDAY_NOON, limits_exempt=True),
    "no_active_plan": lambda database, user_id, plan_id: pause_plan(database, plan_id),
    "adjusted_tonight": lambda database, user_id, plan_id: save_adjustment(
        database, user_id, plan_id, "nightly", WEDNESDAY_NOON - timedelta(hours=1)),
    "plan_building": lambda database, user_id, plan_id: plan_generation_runs.start_run(
        database, user_id, {}, WEDNESDAY_NOON, limits_exempt=True),
    "check_in_running": lambda database, user_id, plan_id: database.execute(
        *running_check_in_row(user_id, plan_id, WEDNESDAY_NOON)),
    "no_weeks_ahead": lambda database, user_id, plan_id: database.execute(
        "UPDATE workouts SET status = 'skipped' WHERE plan_id = ? AND scheduled_date >= '2026-11-30'", (plan_id,)),
}


@pytest.mark.parametrize("code, setup", REFUSALS.items(), ids=REFUSALS)
def test_a_pace_change_is_refused_with_its_code_and_nothing_started(backend_db, code, setup):
    database, user_id, plan_id, _, _ = _seeded(backend_db)
    setup(database, user_id, plan_id)
    before = database.execute("SELECT id FROM pace_changes")
    pace = ("balanced", None) if code == "unchanged" else ("habit", 40)

    assert pace_change.start_pace_change(database, user_id, *pace, WEDNESDAY_NOON, limits_exempt=False) == (None, code)
    assert database.execute("SELECT id FROM pace_changes") == before
    assert usage_kinds(database, user_id) == []  # a refusal for another reason never uses up a place


def test_a_pace_change_claims_her_place_as_it_starts_and_her_fifth_coach_job_in_30_days_is_refused(backend_db):
    database, user_id, _, _, _ = _seeded(backend_db)
    take_places(database, user_id, ("check_in", "strength_fill", "check_in"), WEDNESDAY_NOON)

    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=False)
    assert usage_kinds(database, user_id)[-1] == ("pace_change", pace_change_id)

    plan_generation_runs.finish_job(database, "pace_changes", pace_change_id, "failed", WEDNESDAY_NOON)
    with refused_at_limit("coach_job_limit", "2026-12-22"):
        pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON, limits_exempt=False)
    assert database.execute("SELECT id FROM pace_changes WHERE status = 'running'") == []
    assert len(usage_kinds(database, user_id)) == 4


# Each refusal against the one after it: the first one set up wins (a running pace change even on a paused plan).
REFUSAL_PAIRS = [("pace_change_running", "no_active_plan"), ("no_active_plan", "plan_building"),
                 ("unchanged", "adjusted_tonight"), ("adjusted_tonight", "plan_building"),
                 ("plan_building", "check_in_running"), ("check_in_running", "no_weeks_ahead")]


@pytest.mark.parametrize("first, second", REFUSAL_PAIRS, ids=[f"{a}-before-{b}" for a, b in REFUSAL_PAIRS])
def test_when_two_refusals_hold_a_pace_change_gets_the_same_one_as_before(backend_db, first, second):
    # [A1] The shared "which coach job is running" read keeps each start's refusal order.
    database, user_id, plan_id, _, _ = _seeded(backend_db)
    REFUSALS[first](database, user_id, plan_id)
    REFUSALS[second](database, user_id, plan_id)
    pace = ("balanced", None) if "unchanged" in (first, second) else ("habit", 40)

    assert pace_change.start_pace_change(database, user_id, *pace, WEDNESDAY_NOON, limits_exempt=True) == (None, first)


def test_a_pace_change_starts_in_five_database_trips(backend_db):
    database, user_id, plan_id, _, _ = _seeded(backend_db)
    counting = CountingDatabase(database)

    pace_change_id, refusal = pace_change.start_pace_change(counting, user_id, "habit", 40, WEDNESDAY_NOON,
                                                            limits_exempt=True)

    assert refusal is None
    # ending stopped jobs, the plan with every job's flag and its last run day, already adjusted today,
    # a planned run ahead, the insert that returns its id
    assert counting.calls == 5
    assert database.execute("SELECT plan_id, status FROM pace_changes WHERE id = ?", (pace_change_id,)) == [
        {"plan_id": plan_id, "status": "running"}]


def test_a_pace_change_still_running_past_the_worker_limit_has_stopped_and_frees_the_next_start(backend_db):
    database, user_id, _, _, _ = _seeded(backend_db)
    stopped, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON, limits_exempt=True)
    later = WEDNESDAY_NOON + plan_generation_runs.STALE_AFTER + timedelta(minutes=1)

    assert pace_change.latest_pace_change(database, user_id, later)["status"] == "failed"
    assert pace_change.start_pace_change(database, user_id, "habit", 40, later, limits_exempt=True)[1] is None


def _skip_a_run_ahead(database, user_id, plan_id):
    database.execute("UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE plan_id = ?"
                     " AND scheduled_date = '2026-12-02'", (plan_id,))


def _add_a_leg_day_between_runs(database, user_id, plan_id):
    database.execute(*strength_workout_row(user_id, plan_id, day="2026-12-03"))


def _pause(database, user_id, plan_id):
    pause_plan(database, plan_id)


def _nightly_saves(database, user_id, plan_id):
    save_adjustment(database, user_id, plan_id, "nightly", datetime.now(timezone.utc))


def _add_a_run_on_a_day_it_uses(database, user_id, plan_id):  # [A1] POST /workouts: a one-off, not the plan's
    database.execute(*workout_row(user_id, None, day="2026-12-02", title="Added run", session_type="easy_run",
                                  steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800))


MEANWHILE = {"she_skips_a_run_it_replaces": _skip_a_run_ahead, "she_adds_a_leg_day_next_to_its_runs":
             _add_a_leg_day_between_runs, "she_pauses": _pause, "the_nightly_coach_saves": _nightly_saves,
             "she_adds_her_own_run_on_a_day_it_uses": _add_a_run_on_a_day_it_uses}


@pytest.mark.parametrize("edit", MEANWHILE.values(), ids=MEANWHILE)
def test_a_pace_change_saves_nothing_when_the_plan_changes_while_the_coach_answers(backend_db, monkeypatch, edit):
    # Her edit (or the night's change) is the newer decision: the re-plan isn't saved over it.
    database, user_id, plan_id, _, _ = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=True)
    client = RunsDuringCall(lambda: edit(database, user_id, plan_id), json.dumps(_gentler_reply()))

    pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY, client=client)

    assert job_status(database, "pace_changes", pace_change_id) == "failed"
    assert database.execute("SELECT id FROM adjustments WHERE source = 'app_edit'") == []
    assert database.execute("SELECT id FROM workouts WHERE adjustment_id IS NOT NULL") == []
    assert database.execute("SELECT progression FROM plans WHERE id = ?", (plan_id,))[0]["progression"] == "balanced"


def test_a_pace_change_saves_nothing_when_the_coachs_reply_fails_its_checks(backend_db, monkeypatch):
    database, user_id, plan_id, ids, _ = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=True)
    too_long = dict(_gentler_reply(), workouts=[dict(w, blocks=w["blocks"] * 2) for w in _gentler_reply()["workouts"]])

    pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY, client=FakeClient(text=json.dumps(too_long)))

    assert job_status(database, "pace_changes", pace_change_id) == "failed"
    _nothing_saved(database, plan_id, ids)


def test_a_pace_change_event_delivered_twice_asks_the_coach_once(backend_db, monkeypatch):
    database, user_id, _, _, _ = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=True)
    client = FakeClient(text=json.dumps(_gentler_reply()))

    for _ in range(2):
        pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY, client=client)

    assert (len(client.calls), job_status(database, "pace_changes", pace_change_id)) == (1, "done")
    assert len(database.execute("SELECT id FROM adjustments")) == 1


def test_a_pace_change_saved_today_stops_another_one_starting_that_day(backend_db, monkeypatch):
    database, user_id, _, _, _ = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=True)
    pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY,
                                client=FakeClient(text=json.dumps(_gentler_reply())))
    later = datetime.now(timezone.utc)

    assert pace_change.start_pace_change(database, user_id, "goal_date", None, later, limits_exempt=True) == (
        None, "adjusted_tonight")


def test_a_pace_change_on_a_plan_without_a_goal_date_keeps_its_length_and_sums_up_the_first_new_week(
        backend_db, monkeypatch):
    # [A2] No goal date: nothing to move. The summary (the app's done note) compares this week's planned running
    # minutes with the first re-planned week's.
    database, user_id, plan_id, _, _ = _seeded(backend_db, target_date=None)
    FakeCorosCalendar().install(monkeypatch)
    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=True)

    pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY,
                                client=FakeClient(text=json.dumps(_gentler_reply(shift=0))))

    latest = pace_change.latest_pace_change(database, user_id, WEDNESDAY_NOON)
    assert {key: latest.get(key) for key in ("status", "fromDate", "before", "after", "goalShiftDays")} == {
        "status": "done", "fromDate": "2026-11-30", "before": {"weekRunMin": 120}, "after": {"weekRunMin": 100},
        "goalShiftDays": 0}
    assert "newTargetDate" not in latest
    [plan] = database.execute("SELECT progression, target_date, weeks_total FROM plans WHERE id = ?", (plan_id,))
    assert dict(plan) == {"progression": "habit", "target_date": None, "weeks_total": 4}


def test_a_pace_change_on_a_plan_without_a_goal_date_never_adds_weeks(backend_db, monkeypatch):
    # [A3] Without a goal date the coach can't add weeks: a reply that does is refused (after its retry).
    database, user_id, plan_id, _, _ = _seeded(backend_db, target_date=None)
    FakeCorosCalendar().install(monkeypatch)
    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=True)

    pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY,
                                client=FakeClient(text=json.dumps(_gentler_reply(shift=7))))

    assert job_status(database, "pace_changes", pace_change_id) == "failed"
    assert database.execute("SELECT id FROM adjustments") == []
    assert database.execute("SELECT weeks_total FROM plans WHERE id = ?", (plan_id,))[0]["weeks_total"] == 4


def test_a_pace_change_asks_nothing_when_a_check_in_saved_before_its_worker_started(backend_db, monkeypatch):
    # [A4] The plan already changed today between her tap and the worker: no paid call, nothing saved.
    database, user_id, plan_id, _, _ = _seeded(backend_db)
    FakeCorosCalendar().install(monkeypatch)
    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=True)
    save_adjustment(database, user_id, plan_id, "check_in", datetime.now(timezone.utc))
    client = FakeClient(text=json.dumps(_gentler_reply()))

    pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY, client=client)

    assert (len(client.calls), job_status(database, "pace_changes", pace_change_id)) == (0, "failed")
    assert database.execute("SELECT id FROM adjustments WHERE source = 'app_edit'") == []


def test_only_one_of_two_pace_changes_started_at_the_same_moment_runs(backend_db, monkeypatch):
    # [A5] Both pass the "already running" read; the one-running index lets only the first row in.
    database, user_id, _, _, _ = _seeded(backend_db)
    no_job_seen_running(monkeypatch, pace_change)

    first = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON, limits_exempt=True)
    second = pace_change.start_pace_change(database, user_id, "goal_date", None, WEDNESDAY_NOON, limits_exempt=True)

    assert (first[1], second) == (None, (None, "pace_change_running"))
    assert len(database.execute("SELECT id FROM pace_changes")) == 1


def test_a_pace_change_before_the_plans_first_week_re_plans_from_its_first_day_never_before_it(backend_db):
    # [A6] Built on Sunday 6 Dec after 21:00, the plan starts Mon 14 Dec (the Monday after next). Changing its pace
    # that night re-plans from its first day: the coach is never asked for runs before the plan starts.
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(database, *[
        {"day": day, "steps_json": json.dumps(easy_run_steps(30)), "planned_duration_seconds": 1800,
         "session_type": "easy_run"} for monday in (date(2026, 12, 14), date(2026, 12, 21)) for day in run_days(monday)],
        start_date="2026-12-14", weeks_total=2, target_date="2026-12-27", progression="balanced")

    situation, replaced = pace_change.build_pace_situation(
        database, user_id, read_active_plan(database, user_id), date(2026, 12, 6), "habit", 40)

    assert (situation["replan_from"], situation["first_week"]) == ("2026-12-14", 1)
    assert len(replaced) == 8
    # Her level is the plan's first week as planned (4 runs of 30 running minutes), not an empty week before it.
    assert (situation["this_week"]["week_total_run_min"], situation["this_week"]["longest_run_run_min"]) == (120, 30)
    # The goal-date guide comes along as a hint: 120 running minutes already pass a 5K's weekly level, but a longest
    # run of 30 has to grow to 50 first, so the 27 Dec goal date is too soon.
    assert (situation["goal_run"]["goal_type"], situation["goal_run"]["run_min"]) == ("5k", 50)
    hint = situation["goal_date_estimate"]
    assert hint["fits"] is False and hint["weeks_late"] > 0


# [A8] A plan starting Thu 17 Dec: week 1 (from Mon 14) is short, Thu and Sat at 30 running minutes; week 2 has 4 runs
# of 30, which the new plan was allowed (week 1 as a full week: 60 + 2 × 30). A pace change before the start or during
# week 1 re-plans from week 2 and leaves week 1 as built; keeping week 2 at its planned level is no rise, so it passes,
# never held to 10% over the short week's 60.
@pytest.mark.parametrize("today", [date(2026, 12, 13), date(2026, 12, 18)], ids=["before_the_start", "in_week_1"])
def test_a_pace_change_on_a_plan_starting_mid_week_re_plans_from_week_2_without_shrinking_it(backend_db, today):
    from backend.plan_validation import check_pace_change
    from tests.support.plan_replies import easy_run_workout

    database = backend_db[0]
    runs = ["2026-12-17", "2026-12-19", *run_days(date(2026, 12, 21))]
    user_id, _ = seed_user_with_plan(database, *[
        {"day": day, "steps_json": json.dumps(easy_run_steps(30)), "planned_duration_seconds": 1800,
         "session_type": "easy_run"} for day in runs],
        start_date="2026-12-14", first_day="2026-12-17", weeks_total=2, target_date="2026-12-27",
        progression="balanced")

    situation, replaced = pace_change.build_pace_situation(
        database, user_id, read_active_plan(database, user_id), today, "balanced", None)

    assert (situation["replan_from"], situation["first_week"], len(replaced)) == ("2026-12-21", 2, 4)
    reply = {"weeks": [{"week": 2, "title": "Week 2", "phase": "build", "deload": False, "weekly_run_min": 120,
                        "focus": "Steady"}],
             "workouts": [easy_run_workout(date.fromisoformat(day), 2, 30) for day in run_days(date(2026, 12, 21))],
             "goal_shift_days": 0, "summary": "Same weeks."}
    assert [p for p in check_pace_change(reply, situation) if "run min after" in p] == []


def test_a_run_she_added_before_the_pace_change_on_the_sunday_before_it_never_blocks_the_save(backend_db, monkeypatch):
    # [A7] Her own run on Sun 29 Nov, added before she asked: the coach sees it (the runs just before Monday) and
    # starts its weeks on Mon 30 Nov. Nothing changed while it answered, so the re-plan saves.
    database, user_id, plan_id, _, _ = _seeded(backend_db)
    database.execute(*workout_row(user_id, None, day="2026-11-29", title="Added run", session_type="easy_run",
                                  steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800))
    FakeCorosCalendar().install(monkeypatch)
    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=True)

    pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY,
                                client=FakeClient(text=json.dumps(_gentler_reply())))

    assert job_status(database, "pace_changes", pace_change_id) == "done"
    assert database.execute("SELECT progression FROM plans WHERE id = ?", (plan_id,))[0]["progression"] == "habit"


def test_a_run_she_adds_while_the_coach_answers_on_an_empty_sunday_before_its_monday_run_still_fails_the_save(
        backend_db, monkeypatch):
    # [A8] Sun 29 Nov's plan run was skipped before she asked, so the coach saw no run that day. Her own run added
    # there while it answered, next to the coach's Mon 30 Nov run, is a change it never saw: nothing is saved.
    database, user_id, plan_id, _, _ = _seeded(backend_db)
    database.execute("UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE plan_id = ?"
                     " AND scheduled_date = '2026-11-29'", (plan_id,))
    FakeCorosCalendar().install(monkeypatch)
    pace_change_id, _ = pace_change.start_pace_change(database, user_id, "habit", 40, WEDNESDAY_NOON,
                                                      limits_exempt=True)
    client = RunsDuringCall(lambda: database.execute(*workout_row(
        user_id, None, day="2026-11-29", title="Added run", session_type="easy_run",
        steps_json=json.dumps(easy_run_steps(30)), planned_duration_seconds=1800)), json.dumps(_gentler_reply()))

    pace_change.run_pace_change(database, CREDS, pace_change_id, WEDNESDAY, client=client)

    assert job_status(database, "pace_changes", pace_change_id) == "failed"
    assert database.execute("SELECT progression FROM plans WHERE id = ?", (plan_id,))[0]["progression"] == "balanced"
