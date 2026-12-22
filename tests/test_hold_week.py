"""Seam: `hold_next_week(database, user_id, now)`: "This is too much" turns next plan week into a hold week
(running minutes no more than this week's, no run longer than this week's longest), checked in the database. Her
local date comes from her saved time zone."""

import json
from datetime import datetime, timedelta, timezone

import pytest

from backend.hold_week import HoldWeekError, hold_next_week, hold_to_level, plan_hold
from backend.planned_workouts import parse_steps, week_level_of, whole_minutes
from backend.workout_steps import flat_steps, run_step_minutes
from tests.support.core_rows import WEEK_2_MONDAY_10AM, busy_plan_refusals, seed_user_with_plan, set_timezone
from tests.support.database import CountingDatabase, RacingDatabase, saved_done
from tests.support.fake_coros_api import MELBOURNE, walk_then_run_steps

MONDAY_10AM = WEEK_2_MONDAY_10AM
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
    counting = CountingDatabase(database)

    held = hold_next_week(counting, user_id, MONDAY_10AM)

    assert counting.calls == 3  # the plan with her time zone and its refusals, the two weeks' runs, the save
    # The 28 and 36 take the cut, longest first; the 22s are already under this week's level and stay whole.
    assert held == {"weekStart": "2026-12-14", "shortened": 2, "alreadyHeld": False}
    shortened_days = {"2026-12-16", "2026-12-18"}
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
    assert {row["scheduled_date"]: row["adjustment_id"] for row in next_week} == {
        row["day"]: adjustment["id"] if row["day"] in shortened_days else None for row in NEXT_WEEK}
    old_ids = {row["id"] for row in before if row["scheduled_date"] in shortened_days}
    assert {row["id"] for row in rows if row["status"] == "replaced"} == old_ids
    # This week and the week after keep their planned minutes: the plan steps back once, then carries on.
    untouched = lambda rows: [row for row in rows if not "2026-12-14" <= row["scheduled_date"] <= "2026-12-20"]
    assert untouched(rows) == untouched(before)

    # Pressed again: already at this week's level, nothing written.
    saved = _rows(database, plan_id)
    assert hold_next_week(database, user_id, MONDAY_10AM) == {
        "weekStart": "2026-12-14", "shortened": 0, "alreadyHeld": True}
    assert _rows(database, plan_id) == saved

    # The nightly check saves one of next week's runs while she holds: nothing is saved.
    other_user, other_plan = _seed(database)
    racing = RacingDatabase(database, saved_done(next(row["id"] for row in _rows(database, other_plan)
                                                       if row["scheduled_date"] == "2026-12-18")))
    unchanged = _rows(database, other_plan)
    with pytest.raises(HoldWeekError) as refused:
        hold_next_week(racing, other_user, MONDAY_10AM)
    assert refused.value.code == "plan_changed"
    assert [row for row in _rows(database, other_plan) if row["status"] == "replaced"] == []
    assert len(_rows(database, other_plan)) == len(unchanged)
    assert database.execute("SELECT id FROM adjustments WHERE plan_id = ?", (other_plan,)) == []

    # Refusals save nothing.
    not_started_user, _ = _seed(database, start_date="2026-12-14")
    last_week_user, _ = _seed(database)
    refusals = [
        (not_started_user, MONDAY_10AM, "not_started", lambda: None),
        (last_week_user, MONDAY_10AM + timedelta(weeks=2), "last_week", lambda: None),
    ]
    refusals += [(user_id, MONDAY_10AM, code, set_up)
                 for code, set_up in busy_plan_refusals(database, user_id, plan_id, MONDAY_10AM)]
    for who, now, code, set_up in refusals:
        set_up()
        with pytest.raises(HoldWeekError) as refused:
            hold_next_week(database, who, now)
        assert refused.value.code == code
    assert _rows(database, plan_id) == saved


# Her local date comes from her saved time zone: at 21:30 Sunday 13 Dec in Melbourne it's already 00:30 Monday 14 Dec
# on Kiritimati (UTC+14), so "next week" there is the plan's last week, not the week of 14 Dec.
@pytest.mark.parametrize("zone, week_start", [
    ("Australia/Melbourne", "2026-12-14"), ("Pacific/Kiritimati", "2026-12-21")])
def test_next_week_is_the_one_after_her_local_date_in_her_saved_time_zone(backend_db, zone, week_start):
    database = backend_db[0]
    user_id, _ = _seed(database)
    set_timezone(database, user_id, zone)
    now = datetime(2026, 12, 13, 21, 30, tzinfo=MELBOURNE)

    held = hold_next_week(database, user_id, now)

    assert (held["weekStart"], held["alreadyHeld"]) == (week_start, False)


# A plan from Wed 2 Dec: week 1 (Mon 30 Nov to Sun 6 Dec) is short, 3 of its 4 run days, 65 running minutes. As a
# full week that's 65 + 1 more run at its shortest (20) = 85, the level next week is held to, never the short week's
# 65. Next week plans 22 + 28 + 22 + 30 = 102, no run over week 1's longest (25). The same runs as week 2 of a plan
# from Wed 25 Nov are a full week: next week is held to their 65.
SHORT_WEEK_1 = _week(["2026-12-02", "2026-12-04", "2026-12-06"], [20, 25, 20])
AFTER_SHORT_WEEK_1 = _week(["2026-12-08", "2026-12-10", "2026-12-11", "2026-12-13"], [22, 28, 22, 30])


@pytest.mark.parametrize("start_date, first_day, level", [
    ("2026-11-30", "2026-12-02", 85),
    ("2026-11-23", "2026-11-25", 65),  # [A2]
], ids=["short_week_1_as_a_full_week", "week_2_of_a_wednesday_start_as_planned"])
def test_after_a_short_week_1_next_week_is_held_to_its_level_as_a_full_week_even_before_her_first_day(
        backend_db, start_date, first_day, level):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, *[dict(row) for row in SHORT_WEEK_1 + AFTER_SHORT_WEEK_1],
                                           start_date=start_date, first_day=first_day, weeks_total=3)
    tuesday_before_her_first_day = datetime(2026, 12, 1, 10, 0, tzinfo=MELBOURNE)

    held = hold_next_week(database, user_id, tuesday_before_her_first_day)

    assert held["weekStart"] == "2026-12-07" and held["alreadyHeld"] is False
    next_week = _live(_rows(database, plan_id), "2026-12-07", "2026-12-13")
    running = [round(run_step_minutes(json.loads(row["steps_json"]))) for row in next_week]
    assert sum(running) == level and max(running) <= 25, running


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
    # A run the nightly check moved counts once (its missed original): this week is 40, not 60.
    ([_row("a", 20), _row("m", 20, status="missed"), {**_row("copy", 20), "moved_copy": 1}],
     [_row("n1", 25), _row("n2", 25)], {"n1", "n2"}, {"n1": 20, "n2": 20}),
])
def test_plan_hold_shortens_only_changeable_running_time(this_week, next_week, changeable, expected):
    shortened = plan_hold(this_week, next_week, changeable)["shortened"]

    assert {run_id: round(run_step_minutes(steps)) for run_id, steps in shortened.items()} == expected
    if "b" in shortened:
        assert {"name": "Steady run", "duration_minutes": 5} in shortened["b"]


def test_plan_hold_caps_each_run_at_the_most_running_minutes_of_any_run_this_week_not_the_longest_runs():
    # [A1] This week's longest run is a 35-min walk/run with 15 running; an easy run (30 min) has 20 running. The run
    # cap is 20, not the longest run's 15: next week's 22-minute run is cut to 20.
    walk_run = {"id": "wr", "status": "planned", "session_type": "walk_run",
                "steps_json": json.dumps(walk_then_run_steps(20, 15))}

    shortened = plan_hold([walk_run, _row("a", 20)], [_row("n", 22)], {"n"})["shortened"]

    assert {run_id: round(run_step_minutes(steps)) for run_id, steps in shortened.items()} == {"n": 20}


def _walk_run_row(row_id, repeat, run_minutes=1):
    """A walk-run: `repeat` × (`run_minutes` easy running, 2 min easy walking)."""
    return {"id": row_id, "session_type": "walk_run", "status": "planned", "steps_json": json.dumps(
        [{"repeat": repeat, "steps": [{"name": "Easy run", "duration_minutes": run_minutes},
                                      {"name": "Easy walk", "duration_minutes": 2}]}])}


@pytest.mark.parametrize("this_week, next_week, week_total, kept, cut_to", [
    # Walk-runs 8/8/7 this week (23, longest 8), three 8 × 1-min walk-runs next (24): one run loses one 15 s per
    # repeat (8 → 6) and the week ends at 22, not a step back to 18.
    ([_walk_run_row("a", 8), _walk_run_row("b", 8), _walk_run_row("c", 7)],
     [_walk_run_row("x", 8), _walk_run_row("y", 8), _walk_run_row("z", 8)], 22, None, [6]),
    # Fits only on the last cuts: 13-min run → 1 (its last whole minute), 7 × 2 → 4 and 8 × 1 → 4 at their 30-second
    # steps (9 = this week's 9).
    ([_row("a", 9)], [_row("e", 13), _walk_run_row("w7", 7, run_minutes=2), _walk_run_row("w8", 8)], 9, None, None),
    # 95 this week (longest 30), next week 22/28/22/30 (102): the longest runs take the 7-minute cut, longest first;
    # the 22-minute runs are already under the level and stay whole.
    ([_row("a", 20), _row("b", 25), _row("c", 20), _row("d", 30)],
     [_row("n1", 22), _row("n2", 28), _row("n3", 22), _row("n4", 30)], 95, {"n1", "n3"}, None),
    # Over by one minute, with the longest run an 8 × 1-min walk-run (its smallest cut is 2 minutes): the 6-minute
    # easy run takes the one minute and the walk-run, already at this week's longest, stays whole (15, not 14).
    ([_row("a", 8), _row("b", 7)], [_walk_run_row("w", 8), _row("e", 6), _row("s", 2)], 15, {"w", "s"}, [5]),
    # Over by three, with the longest run an 8 × 2-min walk-run (cuts of 2) and the other a 12 × 1-min walk-run
    # (a cut of 3): the 12 × 1 alone lands exactly on 25 and the 16, already at this week's longest, stays whole.
    ([_walk_run_row("a", 8, run_minutes=2), _row("b", 9)],
     [_walk_run_row("w16", 8, run_minutes=2), _walk_run_row("w12", 12)], 25, {"w16"}, [9]),
])
def test_plan_hold_trims_the_longest_runs_in_15_second_steps_until_the_week_fits(
        this_week, next_week, week_total, kept, cut_to):
    levels = [whole_minutes(row) for row in this_week]
    cap_week, cap_run = week_level_of(levels)["week_total_run_min"], max(level.running for level in levels)

    shortened = plan_hold(this_week, next_week, {row["id"] for row in next_week})["shortened"]

    held = {row["id"]: shortened.get(row["id"], parse_steps(row["steps_json"])[0]) for row in next_week}
    running = {run_id: round(run_step_minutes(steps)) for run_id, steps in held.items()}
    assert sum(running.values()) == week_total <= cap_week, running
    assert max(running.values()) <= cap_run, running
    if kept is not None:
        assert not kept & shortened.keys(), shortened.keys()
    if cut_to is not None:  # the whole minutes of each shortened run
        assert [running[run_id] for run_id in shortened] == cut_to
    for steps in shortened.values():  # every running step keeps at least 30 s
        assert all(step["duration_minutes"] * 60 >= 30 for step in flat_steps(steps)
                   if step["name"].endswith("run") and "duration_minutes" in step), steps


# A run that can't lose a whole running minute is left exactly as planned (no pointless 15-second cuts), and another
# run takes the cut.
def test_plan_hold_leaves_a_run_that_cant_lose_a_whole_minute_untouched():
    # 8 min of strides (a step Cadence didn't write) + 3 × 45 s easy running = 10.25 → 10: trimming to 3 × 30 s still
    # rounds to 10, so it stays as planned and the 3-minute run is cut to 1 instead.
    stuck = {"id": "s", "session_type": "easy_run", "status": "planned", "steps_json": json.dumps(
        [{"name": "Strides", "duration_minutes": 8},
         {"repeat": 3, "steps": [{"name": "Easy run", "duration_minutes": 0.75},
                                 {"name": "Easy walk", "duration_minutes": 1}]}])}

    shortened = plan_hold([_row("a", 11)], [stuck, _row("n", 3)], {"s", "n"})["shortened"]

    assert set(shortened) == {"n"}
    assert round(run_step_minutes(shortened["n"])) == 1


@pytest.mark.parametrize("this_week, next_week, changeable", [
    # A run it can't change is over this week's longest.
    ([_row("a", 20)], [_row("early", 25), _row("n", 10)], {"n"}),
    # No run it can change, and the runs it can't (each under this week's longest) add up to more than this week.
    ([_row("a", 10), _row("b", 10)], [_row("x", 10), _row("y", 10), _row("z", 10)], set()),
    ([_row("a", 20)], [_row("x", 15), _row("y", 15)], set()),
    # Its only changeable run at its 30-second steps still leaves it over: 9 fixed + an 8 × 1-min walk-run at 4 > 10.
    ([_row("a", 10)], [_row("f", 9), _walk_run_row("w", 8)], {"w"}),
    # Only cutting the 3-minute run to a 30-second token run (0 whole minutes) would fit: refused instead.
    ([_row("a", 10)], [_row("f", 10), _row("n", 3)], {"n"}),
])
def test_plan_hold_refuses_a_week_that_cant_fit_even_at_its_shortest_steps(this_week, next_week, changeable):
    with pytest.raises(HoldWeekError) as refused:
        plan_hold(this_week, next_week, changeable)
    assert refused.value.code == "cant_hold"


def test_hold_to_level_keeping_the_closest_cuts_each_changeable_run_to_its_shortest_when_nothing_fits():
    # The nightly hold after an unplanned run never fails: the same week `plan_hold` refuses lands as near as it can.
    # Its 8 × 1-min walk-run at its 30-second steps is 4 running minutes; the fixed run stays as planned.
    runs = [_row("f", 9), _walk_run_row("w", 8)]

    shortened = hold_to_level(runs, {"w"}, 10, 10, keep_closest=True)

    assert set(shortened) == {"w"}
    assert round(run_step_minutes(shortened["w"])) == 4


# [A6] A run before the earliest change day (from 22:00 Melbourne: the day after tomorrow) stays as planned but counts.
def test_from_22_00_next_mondays_run_stays_and_counts_while_the_later_ones_take_the_cut(backend_db):
    database = backend_db[0]
    monday = _week(["2026-12-14"], [30])[0]
    user_id, plan_id = seed_user_with_plan(database, *[dict(row) for row in THIS_WEEK + [monday] + NEXT_WEEK],
                                           start_date="2026-11-30", weeks_total=4)
    [kept] = [row for row in _rows(database, plan_id) if row["scheduled_date"] == "2026-12-14"]
    sunday_10_30pm = datetime(2026, 12, 13, 11, 30, tzinfo=timezone.utc)

    held = hold_next_week(database, user_id, sunday_10_30pm)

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
    with pytest.raises(HoldWeekError) as refused:
        plan_hold(this_week, [_row("n", 20)], {"n"})
    assert refused.value.code == "cant_hold"


# [A9] Every shortened run reaches the watch: the sync spots its changed steps.
def test_every_shortened_run_already_on_the_watch_is_updated_by_the_next_sync(backend_db, monkeypatch):
    from backend.calendar_sync import sync_calendar
    from tests.support.account_logins import SECRET_WITH_OLD_LOGINS
    from tests.support.fake_coros_api import FakeCorosCalendar, melbourne_today

    database = backend_db[0]
    today = melbourne_today()
    this_monday = today - timedelta(days=today.weekday())
    day = lambda offset: (this_monday + timedelta(days=offset)).isoformat()
    # 95 running minutes this week (longest 30); next week 96 (28, 22, 24, 22): only the 28 takes the minute's cut,
    # on next Monday, which is on the watch whatever weekday today is.
    user_id, plan_id = seed_user_with_plan(
        database, *_week([day(0), day(1), day(2), day(3)], [20, 25, 20, 30]),
        *_week([day(7), day(8), day(9), day(10)], [28, 22, 24, 22]),
        start_date=day(-7), weeks_total=4)
    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    sync_calendar(database, SECRET_WITH_OLD_LOGINS, user_id, today)  # next week's runs in reach go on the watch
    ten_am = datetime.combine(today, datetime.min.time(), MELBOURNE).replace(hour=10)

    assert hold_next_week(database, user_id, ten_am)["shortened"] == 1
    sync_calendar(database, SECRET_WITH_OLD_LOGINS, user_id, today)

    window = {(today + timedelta(days=offset)).isoformat() for offset in range(1, 8)}
    on_watch = {str(entry["happenDay"]): entry["duration"] for entry in coros.entries}
    held = [row for row in _live(_rows(database, plan_id), day(7), day(13)) if row["scheduled_date"] in window]
    assert [row["scheduled_date"] for row in held if row["adjustment_id"]] == [day(7)]  # the shortened run
    assert {row["scheduled_date"]: on_watch[row["scheduled_date"].replace("-", "")] for row in held} == {
        row["scheduled_date"]: round(parse_steps(row["steps_json"])[1] * 60) for row in held}
