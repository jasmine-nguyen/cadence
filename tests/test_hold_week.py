"""Seam: `hold_next_week(database, user_id, today, now)`: "This is too much" turns next plan week into a hold week
(running minutes no more than this week's, no run longer than this week's longest), checked in the database."""

import json
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from backend import plan_generation_runs
from backend.hold_week import HoldWeekError, hold_next_week, plan_hold
from backend.planned_workouts import parse_steps
from backend.workout_steps import run_step_minutes
from tests.support.core_rows import running_check_in_row, seed_user_with_plan

TODAY = date(2026, 12, 7)  # Monday of plan week 2
MONDAY_10AM = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)  # 10:00 Melbourne: the earliest change day is Tue 8
MELBOURNE = ZoneInfo("Australia/Melbourne")
BAND = {"intensity_low": 100, "intensity_high": 135}


def _steps(run_minutes):
    """A warm-up walk, one easy run of `run_minutes`, a cool-down walk."""
    return json.dumps([{"name": "Easy walk", "duration_minutes": 5},
                       {"name": "Easy run", "duration_minutes": run_minutes, **BAND},
                       {"name": "Easy walk", "duration_minutes": 5}])


def _week(days, minutes, status="planned"):
    return [{"day": day, "status": status, "steps_json": _steps(run), "planned_duration_s": (run + 10) * 60,
             "session_type": "long_easy_run" if run == max(minutes) else "easy_run",
             "title": "Long run" if run == max(minutes) else "Easy run"}
            for day, run in zip(days, minutes)]


# Plan weeks from Mon 30 Nov: this week (2) is 7-13 Dec, next week (3) 14-20 Dec, the last (4) 21-27 Dec.
THIS_WEEK = (_week(["2026-12-08", "2026-12-09", "2026-12-10"], [20, 25, 20])
             + _week(["2026-12-11"], [30], status="skipped"))  # a skipped run counts at its planned length
NEXT_WEEK = _week(["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18"], [22, 28, 22, 36])  # 108 > 95, 36 > 30
LAST_WEEK = _week(["2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25"], [24, 30, 24, 40])


def _seed(database, **plan):
    return seed_user_with_plan(database, *[dict(row) for row in THIS_WEEK + NEXT_WEEK + LAST_WEEK],
                               **{"start_date": "2026-11-30", "weeks_total": 4, **plan})


def _rows(database, plan_id):
    return [dict(row) for row in database.execute(
        "SELECT id, scheduled_date, status, title, session_type, steps_json, adjustment_id FROM workouts"
        " WHERE plan_id = ? ORDER BY scheduled_date, status", (plan_id,))]


def _live(rows, first_day, last_day):
    return [row for row in rows if first_day <= row["scheduled_date"] <= last_day and row["status"] != "replaced"]


def test_next_week_is_held_at_this_weeks_level_with_runs_shortened_in_one_all_or_nothing_save(backend_db):
    database = backend_db[0]
    user_id, plan_id = _seed(database)
    before = _rows(database, plan_id)

    held = hold_next_week(database, user_id, TODAY, MONDAY_10AM)

    assert held == {"weekStart": "2026-12-14", "shortened": 4, "alreadyHeld": False}
    rows = _rows(database, plan_id)
    next_week = _live(rows, "2026-12-14", "2026-12-20")
    assert [(row["scheduled_date"], row["title"], row["session_type"], row["status"]) for row in next_week] == [
        (row["day"], row["title"], row["session_type"], "planned") for row in NEXT_WEEK]  # shortened, never removed
    steps = [json.loads(row["steps_json"]) for row in next_week]
    running = [round(run_step_minutes(run)) for run in steps]
    assert sum(running) <= 95 and max(running) <= 30, running
    for run in steps:  # warm-up and cool-down kept, heart-rate band kept
        assert (run[0], run[-1]) == ({"name": "Easy walk", "duration_minutes": 5},) * 2
        assert {key: run[1][key] for key in BAND} == BAND

    [adjustment] = database.execute("SELECT id, source, kind, used_ai FROM adjustments WHERE plan_id = ?", (plan_id,))
    assert (adjustment["source"], adjustment["kind"], adjustment["used_ai"]) == ("app_edit", "fatigue", 0)
    assert {row["adjustment_id"] for row in next_week} == {adjustment["id"]}
    old_ids = {row["id"] for row in before if "2026-12-14" <= row["scheduled_date"] <= "2026-12-20"}
    assert {row["id"] for row in rows if row["status"] == "replaced"} == old_ids
    # This week and the week after keep their planned minutes: the plan steps back once, then carries on.
    untouched = lambda rows: [row for row in rows if not "2026-12-14" <= row["scheduled_date"] <= "2026-12-20"]
    assert untouched(rows) == untouched(before)

    # Pressed again: already at this week's level, nothing written.
    saved = _rows(database, plan_id)
    assert hold_next_week(database, user_id, TODAY, MONDAY_10AM) == {
        "weekStart": "2026-12-14", "shortened": 0, "alreadyHeld": True}
    assert _rows(database, plan_id) == saved

    # The nightly check saves one of next week's runs while she holds: nothing is saved.
    other_user, other_plan = _seed(database)
    racing = _RacingDatabase(database, next(row["id"] for row in _rows(database, other_plan)
                                            if row["scheduled_date"] == "2026-12-15"))
    unchanged = _rows(database, other_plan)
    with pytest.raises(HoldWeekError) as refused:
        hold_next_week(racing, other_user, TODAY, MONDAY_10AM)
    assert refused.value.code == "plan_changed"
    assert [row for row in _rows(database, other_plan) if row["status"] == "replaced"] == []
    assert len(_rows(database, other_plan)) == len(unchanged)
    assert database.execute("SELECT id FROM adjustments WHERE plan_id = ?", (other_plan,)) == []

    # Refusals save nothing.
    not_started_user, _ = _seed(database, start_date="2026-12-14")
    last_week_user, _ = _seed(database)
    builds = []
    refusals = [
        (not_started_user, TODAY, "not_started", lambda: None),
        (last_week_user, date(2026, 12, 21), "last_week", lambda: None),
        (user_id, TODAY, "plan_building",
         lambda: builds.append(plan_generation_runs.start_run(database, user_id, {}, MONDAY_10AM))),
        (user_id, TODAY, "check_in_running", lambda: (
            plan_generation_runs.finish_run(database, builds[0], "done", MONDAY_10AM),
            database.execute(*running_check_in_row(user_id, plan_id, MONDAY_10AM)))),
        (user_id, TODAY, "no_active_plan",
         lambda: database.execute("UPDATE plans SET status = 'paused' WHERE id = ?", (plan_id,))),
    ]
    for who, today, code, set_up in refusals:
        set_up()
        with pytest.raises(HoldWeekError) as refused:
            hold_next_week(database, who, today, MONDAY_10AM)
        assert refused.value.code == code
    assert _rows(database, plan_id) == saved


class _RacingDatabase:
    """The database, but the nightly check saves `workout_id` done just before the hold's save reaches it."""

    def __init__(self, database, workout_id):
        self._database, self._workout_id = database, workout_id

    def execute(self, *args, **kwargs):
        return self._database.execute(*args, **kwargs)

    def batch(self, *args, **kwargs):
        self._database.execute("UPDATE workouts SET status = 'done' WHERE id = ?", (self._workout_id,))
        return self._database.batch(*args, **kwargs)


def _row(row_id, run_minutes, session_type="easy_run", status="planned"):
    return {"id": row_id, "steps_json": _steps(run_minutes), "session_type": session_type, "status": status}


DISTANCE_ONLY = {"id": "km", "steps_json": json.dumps([{"name": "Easy run", "duration_meters": 3000}]),
                 "planned_duration_s": None, "session_type": "easy_run", "status": "done"}
BENCHMARK = {"id": "b", "session_type": "benchmark", "status": "planned", "steps_json": json.dumps(
    [{"name": "Easy walk", "duration_minutes": 5}, {"name": "Easy run", "duration_minutes": 10},
     {"name": "Steady run", "duration_minutes": 5}, {"name": "Easy walk", "duration_minutes": 5}])}


@pytest.mark.parametrize("this_week, next_week, changeable, expected", [
    # A distance-only run this week counts 0 for both caps: next week's 25 is capped at 20.
    ([_row("a", 20), DISTANCE_ONLY], [_row("n", 25)], {"n"}, {"n": 20}),
    # A run before the earliest change day stays at full length but counts: the other one takes all of the cut.
    ([_row("a", 20), _row("b", 20)], [_row("early", 20), _row("n", 30)], {"n"}, {"n": 20}),
    # The benchmark's 5-minute steady step stays whole: only its easy running shortens (15 → 12 minutes).
    ([_row("a", 12)], [BENCHMARK], {"b"}, {"b": 12}),
])
def test_plan_hold_shortens_only_changeable_running_time(this_week, next_week, changeable, expected):
    shortened = plan_hold(this_week, next_week, changeable)["shortened"]

    assert {run_id: round(run_step_minutes(steps)) for run_id, steps in shortened.items()} == expected
    if "b" in shortened:
        assert {"name": "Steady run", "duration_minutes": 5} in shortened["b"]


def test_plan_hold_refuses_when_runs_it_cant_change_are_already_over():
    with pytest.raises(HoldWeekError) as refused:
        plan_hold([_row("a", 20)], [_row("early", 25), _row("n", 10)], {"n"})
    assert refused.value.code == "cant_hold"


# [A6] A run before the earliest change day (from 22:00 Melbourne: the day after tomorrow) stays as planned but counts.
def test_from_22_00_next_mondays_run_stays_and_counts_while_the_later_ones_take_the_cut(backend_db):
    database = backend_db[0]
    monday = _week(["2026-12-14"], [30])[0]
    user_id, plan_id = seed_user_with_plan(database, *[dict(row) for row in THIS_WEEK + [monday] + NEXT_WEEK],
                                           start_date="2026-11-30", weeks_total=4)
    [kept] = [row for row in _rows(database, plan_id) if row["scheduled_date"] == "2026-12-14"]
    sunday_10_30pm = datetime(2026, 12, 13, 11, 30, tzinfo=timezone.utc)

    held = hold_next_week(database, user_id, date(2026, 12, 13), sunday_10_30pm)

    assert held == {"weekStart": "2026-12-14", "shortened": 4, "alreadyHeld": False}
    next_week = _live(_rows(database, plan_id), "2026-12-14", "2026-12-20")
    assert next_week[0] == kept  # the same row, still planned, never replaced
    running = [round(run_step_minutes(json.loads(row["steps_json"]))) for row in next_week]
    assert sum(running) <= 95 and max(running) <= 30, running


# [A7] An interval session's repeat group counts every repeat, so it's cut just enough, not to the 30 s floor.
def test_plan_hold_counts_every_repeat_of_an_interval_session():
    intervals = {"id": "n", "session_type": "intervals", "status": "planned", "steps_json": json.dumps(
        [{"name": "Easy walk", "duration_minutes": 5},
         {"repeat": 6, "steps": [{"name": "Easy run", "duration_minutes": 4}, {"name": "Easy walk", "duration_minutes": 1}]},
         {"name": "Easy walk", "duration_minutes": 5}])}

    [steps] = plan_hold([_row("a", 20)], [intervals], {"n"})["shortened"].values()

    assert round(run_step_minutes(steps)) == 20
    assert steps[1]["repeat"] == 6 and steps[1]["steps"][1] == {"name": "Easy walk", "duration_minutes": 1}


# [A8] With no running time this week (none planned, or distance-only runs), next week can't be held at "0 minutes":
# it must never be cut to 30-second runs that only count as 0 by rounding.
@pytest.mark.parametrize("this_week", [[], [DISTANCE_ONLY]])
def test_plan_hold_never_cuts_next_week_to_token_runs_when_this_week_has_no_running_time(this_week):
    try:
        shortened = plan_hold(this_week, [_row("n", 20)], {"n"})["shortened"]
    except HoldWeekError as refused:
        assert refused.code == "cant_hold"
        return
    assert shortened == {}, shortened


# [A9] Every shortened run reaches the watch: the nightly sync matches entries by name (title + whole minutes), so
# a run cut by under 30 s total would keep its old name and its old, longer steps on the watch.
def test_every_shortened_run_already_on_the_watch_is_updated_by_the_next_sync(backend_db, monkeypatch):
    from backend.calendar_sync import sync_calendar
    from tests.support.account_logins import SECRET_WITH_OLD_LOGINS
    from tests.support.fake_coros_api import FakeCorosCalendar, melbourne_today

    database = backend_db[0]
    today = melbourne_today()
    this_monday = today - timedelta(days=today.weekday())
    day = lambda offset: (this_monday + timedelta(days=offset)).isoformat()
    # 95 running minutes this week (longest 30); next week 96 (22, 24, 22, 28): a small cut per run.
    user_id, plan_id = seed_user_with_plan(
        database, *_week([day(0), day(1), day(2), day(3)], [20, 25, 20, 30]),
        *_week([day(7), day(8), day(9), day(10)], [22, 24, 22, 28]),
        start_date=day(-7), weeks_total=4)
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    sync_calendar(database, SECRET_WITH_OLD_LOGINS, user_id, today)  # next week's runs in reach go on the watch
    ten_am = datetime.combine(today, datetime.min.time(), MELBOURNE).replace(hour=10)

    assert hold_next_week(database, user_id, today, ten_am)["shortened"] == 4
    sync_calendar(database, SECRET_WITH_OLD_LOGINS, user_id, today)

    window = {(today + timedelta(days=offset)).isoformat() for offset in range(1, 8)}
    on_watch = {str(entry["happenDay"]): entry["duration"] for entry in coros.entries}
    held = [row for row in _live(_rows(database, plan_id), day(7), day(13)) if row["scheduled_date"] in window]
    assert held
    assert {row["scheduled_date"]: on_watch[row["scheduled_date"].replace("-", "")] for row in held} == {
        row["scheduled_date"]: round(parse_steps(row["steps_json"])[1] * 60) for row in held}
