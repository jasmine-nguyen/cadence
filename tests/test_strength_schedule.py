"""Seam: `change_strength_days(database, user_id, strength_days, now)`: her current plan's strength days
a week, placed on free days from the earliest change day on and removed from then on, checked in the database."""

from datetime import date, datetime, timedelta, timezone

import pytest

from backend import coach_limits, plan_generation_runs, strength_schedule
from backend.plan_validation import strength_focus
from backend.planned_workouts import read_active_plan
from backend.exercise_catalog import refresh_exercise_catalog
from backend.strength_schedule import StrengthDaysError, change_strength_days
from tests.support.account_logins import STORED_SPEEDIANCE, store_login
from tests.support.core_rows import (SAVED_LEGS, WEEK_2_MONDAY_10AM, busy_plan_refusals, new_id, new_user, plan_row,
                                     running_check_in_row, saved_strength_workout_rows, seed_user_with_plan,
                                     set_timezone, strength_push_rows, strength_workout_row, watch_walk_row,
                                     workout_row)
from tests.support.coach_usage import refused_at_limit, take_places, usage_kinds
from tests.support.database import CountingDatabase, RacingDatabase
from tests.support.fake_coros_api import MELBOURNE
from tests.support.strength_replies import (
    FULL_LEGS, LIBRARY, LIGHT_LEGS, OWNED, planned_sets,
)
from tests.support.strength_sets import save_sets, squat_sets

MONDAY_10AM = WEEK_2_MONDAY_10AM
FIRST_DAY, LAST_DAY = "2026-12-08", "2026-12-27"  # the plan's last week ends Sunday 27 Dec
WEEK_STARTS = [date(2026, 11, 30) + timedelta(weeks=week) for week in range(4)]
UPPER = "Upper body & core strength"


def _seed_gym_owner(database, *workouts, **plan_overrides):
    """`seed_user_with_plan` for a person with a Gym Monster: her Speediance login is stored, so strength days are
    hers to change."""
    user_id, plan_id = seed_user_with_plan(database, *workouts, **plan_overrides)
    store_login(database, user_id, "speediance", STORED_SPEEDIANCE)
    return user_id, plan_id


def _run_days():
    """Tuesday to Friday each week: week 1 done, the rest planned. Saturday to Monday are free."""
    return [(start + timedelta(days=offset)).isoformat() for start in WEEK_STARTS for offset in range(1, 5)]


def _runs():
    """A run on each of `_run_days`: week 1 done, the rest planned."""
    return [{"day": day, "status": "completed" if day < "2026-12-07" else "planned"} for day in _run_days()]


def _seed(database):
    user_id, plan_id = _seed_gym_owner(database, *_runs(), start_date="2026-11-30", weeks_total=4,
                                       strength_days_per_week=1)
    database.batch([
        strength_workout_row(user_id, plan_id, day="2026-12-05", focus="upper_core", title=UPPER, status="completed"),
        strength_workout_row(user_id, plan_id, day="2026-12-07", focus="upper_core", title=UPPER),  # before Tue 8
        strength_workout_row(user_id, plan_id, day="2026-12-14", focus="upper_core", title=UPPER),
        strength_workout_row(user_id, plan_id, day="2026-12-21", focus="upper_core", title=UPPER),
    ])
    return user_id, plan_id


def _strength(database, plan_id):
    return [dict(row) for row in database.execute(
        "SELECT id, scheduled_date, session_type, title, status, planned_duration_seconds, steps_json, strength_goal"
        " FROM workouts WHERE type = 'strength' AND plan_id = ? ORDER BY scheduled_date, status", (plan_id,))]


def _plan_strength_settings(database, plan_id):
    return database.execute("SELECT strength_goal, strength_days_per_week, strength_session_minutes FROM plans"
                            " WHERE id = ?", (plan_id,))[0]


def _saved_count(database, plan_id):
    return _plan_strength_settings(database, plan_id)["strength_days_per_week"]


def _assert_week_rules_hold(live, n):
    """Each week from the earliest change day has n live days, none on a run day or past the plan's end, and no
    leg day sits next to a run or another leg day."""
    runs = {date.fromisoformat(day) for day in _run_days()}
    legs = {date.fromisoformat(row["scheduled_date"]) for row in live if row["session_type"] == "legs"}
    for row in live:
        day = date.fromisoformat(row["scheduled_date"])
        assert day not in runs and row["scheduled_date"] <= LAST_DAY, row
        assert strength_focus(row["title"]) == row["session_type"], row
        if row["session_type"] == "legs":
            neighbours = {day - timedelta(days=1), day + timedelta(days=1)}
            assert not neighbours & (runs | legs), row
    for start in WEEK_STARTS[1:]:
        in_week = [row for row in live if start.isoformat() <= row["scheduled_date"]
                   <= (start + timedelta(days=6)).isoformat()]
        assert len(in_week) == n, (start, in_week)


def test_strength_days_are_added_on_free_days_then_removed_from_the_earliest_change_day_and_refusals_save_nothing(
        backend_db):
    database = backend_db[0]
    user_id, plan_id = _seed(database)
    counting = CountingDatabase(database)

    more = change_strength_days(counting, user_id, 2, MONDAY_10AM, limits_exempt=True)

    assert (more["added"], more["removed"], more["fillNeeded"]) == (3, 0, True)
    # the plan with her time zone and its refusals, its runs and strength days, the save, then the next weights' read
    # of upcoming days (none with exercises here, so it stops there)
    assert counting.calls == 4
    assert _saved_count(database, plan_id) == 2
    rows = _strength(database, plan_id)
    live = [row for row in rows if row["status"] in ("planned", "completed")]
    _assert_week_rules_hold(live, 2)
    added = [row for row in live if row["scheduled_date"] >= FIRST_DAY and row["scheduled_date"] not in
             ("2026-12-14", "2026-12-21")]
    assert len(added) == 3 and all(row["steps_json"] is None and row["status"] == "planned" for row in added)
    assert [row["scheduled_date"] for row in live if row["scheduled_date"] < FIRST_DAY] == ["2026-12-05", "2026-12-07"]

    again = change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)
    assert (again["added"], again["removed"]) == (0, 0)
    assert _strength(database, plan_id) == rows

    fewer = change_strength_days(database, user_id, 0, MONDAY_10AM, limits_exempt=True)

    assert (fewer["added"], fewer["removed"]) == (0, 5)
    assert _saved_count(database, plan_id) == 0
    assert [(row["scheduled_date"], row["status"]) for row in _strength(database, plan_id)
            if row["status"] != "replaced"] == [("2026-12-05", "completed"), ("2026-12-07", "planned")]

    before = (_strength(database, plan_id), _saved_count(database, plan_id))
    refusals = [(3, "bad_count", lambda: None)]  # 4 run days leave room for 2 strength days at most
    refusals += [(1, code, set_up) for code, set_up in busy_plan_refusals(database, user_id, plan_id, MONDAY_10AM)]
    for count, code, set_up in refusals:
        set_up()
        with pytest.raises(StrengthDaysError) as refused:
            change_strength_days(database, user_id, count, MONDAY_10AM, limits_exempt=True)
        assert refused.value.code == code
        assert (_strength(database, plan_id), _saved_count(database, plan_id)) == before, code


def _write_before_save(monkeypatch, write):
    """Run `write(change)` between placing the strength days and saving them: something else saved meanwhile."""
    placed = strength_schedule.plan_strength_change

    def placed_then_written(*args, **kwargs):
        change = placed(*args, **kwargs)
        write(change)
        return change

    monkeypatch.setattr(strength_schedule, "plan_strength_change", placed_then_written)


def test_a_run_landing_on_a_new_strength_day_while_it_saves_refuses_the_change_and_saves_nothing(
        backend_db, monkeypatch):
    database = backend_db[0]
    user_id, plan_id = _seed(database)
    before = (_strength(database, plan_id), _saved_count(database, plan_id))
    _write_before_save(monkeypatch, lambda change: database.batch(  # she adds a run on the new day
        [workout_row(user_id, None, day=change["inserts"][0]["date"])]))
    with pytest.raises(StrengthDaysError) as refused:
        change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)

    assert refused.value.code == "plan_changed"
    assert (_strength(database, plan_id), _saved_count(database, plan_id)) == before


# [A1] A plan built ahead starts next Monday, or on the day she picked mid-week: a change before then never puts a
# strength day before its first day, where Plan doesn't show it but the nightly check would still send it to the GM2.
@pytest.mark.parametrize("week_1_runs, first_day", [
    (("2026-12-16", "2026-12-17", "2026-12-18"), {"first_day": "2026-12-16"}),  # Mon 14 and Tue 15 aren't hers
], ids=["wednesday"])
def test_a_plan_not_started_yet_gets_strength_days_only_from_its_first_day(backend_db, week_1_runs, first_day):
    database = backend_db[0]
    user_id, plan_id = _seed_gym_owner(database, *[{"day": day} for day in (
        *week_1_runs, "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25")],
        start_date="2026-12-14", weeks_total=2, **first_day)

    change = change_strength_days(database, user_id, 1, MONDAY_10AM, limits_exempt=True)

    days = [row["scheduled_date"] for row in _strength(database, plan_id)]
    assert days and min(days) >= first_day.get("first_day", "2026-12-14"), days
    # A Wednesday start's week 1 (5 days) holds 3 runs and no strength day (`first_week_split`): only week 2 gets one.
    assert (change["added"], change["weeksShort"]) == (1 if first_day else 2, 0)


# [A3] A plan starting Thu 17 Dec has a short week 1 (Thu to Sun): its share of a 4-run, 1-strength split is 2 runs
# and no strength day (`first_week_split`), as the new-plan checks hold the build to. A strength change before it
# starts (even one keeping the count) gives week 1 its share only, never the full week's.
def test_a_strength_change_gives_a_short_first_week_only_its_share_of_strength_days(backend_db):
    database = backend_db[0]
    user_id, plan_id = _seed_gym_owner(database, *[{"day": day} for day in (
        "2026-12-17", "2026-12-19", "2026-12-22", "2026-12-23", "2026-12-24", "2026-12-25")],
        start_date="2026-12-14", first_day="2026-12-17", weeks_total=2, days_per_week=4, strength_days_per_week=1)

    change_strength_days(database, user_id, 1, MONDAY_10AM, limits_exempt=True)

    days = [row["scheduled_date"] for row in _strength(database, plan_id) if row["status"] == "planned"]
    assert [day for day in days if day <= "2026-12-20"] == [], days
    assert len([day for day in days if day >= "2026-12-21"]) == 1, days


# [A2] The earliest change day is tomorrow until 21:00 Melbourne (an hour before the 22:00 GM2 send), then the day
# after: a day added later than that could miss tonight's send.
@pytest.mark.parametrize("melbourne_time, first_day", [
    ((21, 0), "2026-12-09"), ((22, 30), "2026-12-09"), ((23, 30), "2026-12-09")])
def test_new_strength_days_start_from_the_day_after_tomorrow_from_21_00_melbourne(backend_db, melbourne_time,
                                                                                  first_day):
    database = backend_db[0]
    user_id, plan_id = _seed_gym_owner(database, start_date="2026-11-30", weeks_total=4)
    now = datetime(2026, 12, 7, *melbourne_time, tzinfo=MELBOURNE)

    change = change_strength_days(database, user_id, 1, now, limits_exempt=True)

    assert change["firstDay"] == first_day
    this_week = [row["scheduled_date"] for row in _strength(database, plan_id) if row["scheduled_date"] <= "2026-12-13"]
    assert this_week == [first_day]  # the earliest free day, never one before it


# Her local date comes from her saved time zone, read with the plan: at 20:30 Monday 7 June Melbourne (before the
# 21:00 cut-off) it's already 00:30 Tuesday on Kiritimati (UTC+14), so her earliest change day is Wednesday there.
# An unknown zone counts as Melbourne.
@pytest.mark.parametrize("zone, first_day", [
    ("Pacific/Kiritimati", "2027-06-09")])
def test_new_strength_days_start_after_her_local_today_in_her_saved_time_zone(backend_db, zone, first_day):
    database = backend_db[0]
    user_id, _ = _seed_gym_owner(database, start_date="2027-05-31", weeks_total=4)
    set_timezone(database, user_id, zone)
    now = datetime(2027, 6, 7, 20, 30, tzinfo=MELBOURNE)

    assert change_strength_days(database, user_id, 1, now, limits_exempt=True)["firstDay"] == first_day


def _placed(run_days, rows=(), strength_days=1, first_day="2026-12-07", strength_goal="running"):
    """`plan_strength_change` for one plan week, Mon 7 to Sun 13 Dec, with easy runs on `run_days`."""
    from backend.strength_schedule import plan_strength_change

    return plan_strength_change(date(2026, 12, 7), strength_days, date.fromisoformat(first_day),
                                date(2026, 12, 13), {date(2026, 12, day): "easy_run" for day in run_days}, list(rows),
                                strength_goal=strength_goal)


def _row(day, focus, status="planned", row_id=None):
    return {"id": row_id or f"s{day:02d}", "scheduled_date": f"2026-12-{day:02d}", "focus": focus, "status": status}


# [A3] What a new day trains follows its week: full body when it's the only strength day, or when the week's other one is
# legs (twice on tone), and upper/core once the week has two leg days. Runs Fri 11 and Sat 12; Monday 7 is the earliest
# free day.
@pytest.mark.parametrize("rows, goal, kinds", [
    ((), "running", ["full_body"]),
    ((_row(13, "legs", "completed"),), "running", ["full_body"]),
    ((_row(13, "upper_core"),), "running", ["legs"]),
    ((_row(9, "legs"), _row(13, "legs", "completed")), "running", ["upper_core"]),
])
def test_a_new_strength_day_trains_what_its_week_is_missing(rows, goal, kinds):
    inserts = _placed({11, 12}, rows, len(rows) + 1, strength_goal=goal)["inserts"]
    assert inserts == [{"date": "2026-12-07", "kind": kind} for kind in kinds]


@pytest.mark.parametrize("goal, strength_days, kinds", [
    ("running", 2, ["full_body", "legs"]), ("tone", 2, ["full_body", "full_body"]),
    ("running", 3, ["full_body", "legs", "upper_core"]), ("tone", 3, ["full_body", "legs", "upper_core"]),
])
def test_a_week_without_runs_gets_two_leg_days_apart_mixed_for_her_goal(goal, strength_days, kinds):
    inserts = _placed((), strength_days=strength_days, strength_goal=goal)["inserts"]
    assert sorted(item["kind"] for item in inserts) == sorted(kinds), inserts
    legs = [date.fromisoformat(item["date"]) for item in inserts if item["kind"] != "upper_core"]
    assert (legs[1] - legs[0]).days >= 2


# [A3] A free day next to a run or a leg day is never legs.
@pytest.mark.parametrize("run_days, rows, first_day", [
    ({7, 8, 9, 10, 11}, (_row(12, "legs"),), "2026-12-13"),  # Sun 13: a leg day on Saturday
])
def test_a_new_strength_day_next_to_a_run_or_a_leg_day_is_upper_core(run_days, rows, first_day):
    inserts = _placed(run_days, rows, 1 + len(rows), first_day)["inserts"]
    assert inserts and all(item["kind"] == "upper_core" for item in inserts), inserts


# [A2] With easy runs only: a free day whose next day has no run comes first (Sat 12, not Wed 9), and at most one leg
# day a week has a run the day after (Mon 7 is legs, so Fri 11 is upper & core).
@pytest.mark.parametrize("run_days, strength_days, inserts", [
    ({7, 8, 10, 11}, 1, [("2026-12-12", "full_body")]),
    ({8, 10, 12, 13}, 3, [("2026-12-07", "legs"), ("2026-12-09", "upper_core"), ("2026-12-11", "upper_core")]),
], ids=["prefers_a_day_with_no_run_after_it", "one_leg_day_beside_a_run_a_week"])
def test_a_leg_day_between_easy_runs_prefers_a_free_next_day_and_comes_once_a_week(run_days, strength_days, inserts):
    change = _placed(run_days, strength_days=strength_days)
    assert [(item["date"], item["kind"]) for item in change["inserts"]] == inserts


# [A4] Fewer days replaces the week's latest planned days from the earliest change day; done days and days before it
# stay.
@pytest.mark.parametrize("strength_days, replaced", [(3, ["s11"]), (2, ["s11", "s09"]), (0, ["s11", "s09"])])
def test_fewer_strength_days_replace_the_weeks_latest_planned_days_from_the_earliest_change_day(strength_days,
                                                                                               replaced):
    rows = (_row(7, "upper_core"), _row(8, "legs", "completed"), _row(9, "legs"), _row(11, "upper_core"))
    change = _placed(set(), rows, strength_days, first_day="2026-12-09")
    assert (change["replaced_ids"], change["inserts"]) == (replaced, [])


# [A5] A week with no free day left for every strength day counts once in weeks_short; what fits is still placed.
def test_a_week_without_enough_free_days_counts_as_short():
    change = _placed({7, 8, 9, 10, 11, 12}, strength_days=2)
    assert (change["inserts"], change["weeks_short"]) == ([{"date": "2026-12-13", "kind": "full_body"}], 1)


# [A6] Missed, skipped and added runs take their day too: none is ever a strength day. A walk from the watch isn't a run.
def test_missed_skipped_and_added_run_days_are_never_given_a_strength_day(backend_db):
    database = backend_db[0]
    # Mon 7 an added run, Tue 8 missed, Wed 9 skipped, Thu to Sat planned: Sunday 13, with only a walk, is the only
    # free day.
    week = {"2026-12-08": "missed", "2026-12-09": "skipped", "2026-12-10": "planned", "2026-12-11": "planned",
            "2026-12-12": "planned"}
    user_id, plan_id = _seed_gym_owner(
        database, {"day": "2026-12-07", "plan_id": None},
        *[{"day": day, "status": status} for day, status in week.items()], start_date="2026-12-07", weeks_total=1)
    database.batch([watch_walk_row(user_id, day="2026-12-13")])
    sunday_10am = datetime(2026, 12, 5, 23, 0, tzinfo=timezone.utc)  # Sun 6 Dec, 10:00 Melbourne

    change = change_strength_days(database, user_id, 1, sunday_10am, limits_exempt=True)

    assert (change["firstDay"], change["added"], change["weeksShort"]) == ("2026-12-07", 1, 0)
    assert [row["scheduled_date"] for row in _strength(database, plan_id)] == ["2026-12-13"]


def _skip_monday_14(database):
    database.execute("UPDATE workouts SET status = 'skipped' WHERE type = 'strength' AND scheduled_date = '2026-12-14'")


# A week already holding its count changes nothing: a skipped day counts for its week (and its date stays free), and
# a mid-week change counts the days earlier in that week.
@pytest.mark.parametrize("set_up, days_on", [(_skip_monday_14, 0)],
                         ids=["a_skipped_day_counts_for_its_week"])
def test_a_week_already_holding_its_strength_days_is_left_as_it_is(backend_db, set_up, days_on):
    database = backend_db[0]
    user_id, plan_id = _seed(database)  # 1 a week: Mon 7, 14 and 21 Dec
    set_up(database)
    before = _strength(database, plan_id)

    change = change_strength_days(database, user_id, 1, MONDAY_10AM + timedelta(days=days_on), limits_exempt=True)

    assert (change["added"], change["removed"]) == (0, 0)
    assert _strength(database, plan_id) == before


def _seed_with_workouts(database, upper_core=True):
    """A two-week plan (30 Nov to 13 Dec) with runs on Fri 11 and Sat 12 only, so a change to 2 a week adds a leg day
    and an upper/core day to week 2; its earlier strength days hold saved workouts (`saved_strength_workout_rows`)."""
    user_id, plan_id = _seed_gym_owner(database, {"day": "2026-12-11"}, {"day": "2026-12-12"},
                                       start_date="2026-11-30", weeks_total=2)
    database.batch(saved_strength_workout_rows(user_id, plan_id, upper_core))
    return user_id, plan_id


def _seed_four_run_week(database, thursday="easy_run", saved_legs=LIGHT_LEGS):
    """Week 2 with runs Tue 8 (easy), Thu 10 (`thursday`), Sat 12 (easy) and Sun 13 (long), and the plan's saved
    workouts (`saved_strength_workout_rows`) with `saved_legs` as its leg workout."""
    runs = {"2026-12-08": "easy_run", "2026-12-10": thursday, "2026-12-12": "easy_run", "2026-12-13": "long_easy_run"}
    user_id, plan_id = _seed_gym_owner(database, *[{"day": day, "session_type": kind} for day, kind in runs.items()],
                                       start_date="2026-11-30", weeks_total=2)
    database.batch(saved_strength_workout_rows(user_id, plan_id))
    database.execute("UPDATE workouts SET steps_json = ? WHERE steps_json = ?", (saved_legs, SAVED_LEGS))
    return user_id, plan_id


# Week 2 (Mon 7 - Sun 13) has runs Tue 8, Thu 10 and Sat 12, and Sunday's long run; from Tue 8 (the earliest change
# day) only Wed 9 and Fri 11 are free, each between two runs. One leg day goes between easy runs. With only a
# full-size leg workout saved it waits for the coach to write it a light one.
@pytest.mark.parametrize("thursday, saved_legs, expected", [
    ("easy_run", LIGHT_LEGS, {"2026-12-09": ("legs", LIGHT_LEGS), "2026-12-11": ("upper_core", "upper newer")}),
    ("easy_run", FULL_LEGS, {"2026-12-09": ("legs", None), "2026-12-11": ("upper_core", "upper newer")}),
    ("intervals", LIGHT_LEGS, {"2026-12-09": ("upper_core", "upper newer"),
                               "2026-12-11": ("upper_core", "upper newer")}),
], ids=["light_leg_workout_between_easy_runs", "only_a_full_size_leg_workout_saved", "a_hard_run_beside_each_free_day"])
def test_a_new_leg_day_goes_between_easy_runs_and_copies_only_a_light_leg_workout(
        backend_db, thursday, saved_legs, expected):
    database = backend_db[0]
    user_id, plan_id = _seed_four_run_week(database, thursday, saved_legs)

    change = change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)

    added = _added(database, plan_id)
    assert {row["scheduled_date"]: (row["session_type"], row["steps_json"]) for row in added} == expected
    assert all(strength_focus(row["title"]) == row["session_type"] for row in added), added
    assert (change["added"], change["fillNeeded"]) == (2, saved_legs == FULL_LEGS)
    assert usage_kinds(database, user_id) == []  # exempt: never counted


# While the change saves, Wed 9's new leg day between easy runs is held to what it was placed for: Thursday's run
# turned into a walk-run still saves; turned into intervals refuses it.
@pytest.mark.parametrize("meanwhile, refused", [
    ("UPDATE workouts SET session_type = 'walk_run' WHERE scheduled_date = '2026-12-10'", False),
    ("UPDATE workouts SET session_type = 'intervals' WHERE scheduled_date = '2026-12-10'", True),
], ids=["thursday_made_a_walk_run", "thursday_made_intervals"])
def test_a_leg_day_placed_between_easy_runs_saves_only_while_they_stay_easy(
        backend_db, monkeypatch, meanwhile, refused):
    database = backend_db[0]
    user_id, plan_id = _seed_four_run_week(database)
    _write_before_save(monkeypatch, lambda change: database.execute(meanwhile))
    if refused:
        with pytest.raises(StrengthDaysError) as error:
            change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)
        assert (error.value.code, _added(database, plan_id)) == ("plan_changed", [])  # nothing saved
    else:
        change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)
        assert [(row["scheduled_date"], row["session_type"]) for row in _added(database, plan_id)] == [
            ("2026-12-09", "legs"), ("2026-12-11", "upper_core")]


def _added(database, plan_id):
    """The days the change added: the planned ones in week 2."""
    return [row for row in _strength(database, plan_id) if row["status"] == "planned"
            and row["scheduled_date"] >= FIRST_DAY]


# A plan on tone whose only tone workout is the older upper/core one: the leg day waits for the coach rather than
# copying a workout written for running, and the upper/core day copies the tone one.
_TONE_PLAN = [("UPDATE plans SET strength_goal = 'tone'", ()),
              ("UPDATE workouts SET strength_goal = 'running' WHERE type = 'strength'", ()),
              ("UPDATE workouts SET strength_goal = 'tone' WHERE steps_json = 'upper older'", ())]


@pytest.mark.parametrize("goal_rows, expected, fill_needed", [
    ([], {"legs": SAVED_LEGS, "upper_core": "upper newer"}, False),
    (_TONE_PLAN, {"legs": None, "upper_core": "upper older"}, True),
], ids=["every_focus_has_a_workout", "only_a_workout_for_the_plans_goal_is_copied"])
def test_new_strength_days_copy_the_plans_newest_live_workout_of_their_focus_in_the_same_save(
        backend_db, goal_rows, expected, fill_needed):
    database = backend_db[0]
    user_id, plan_id = _seed_with_workouts(database)
    if goal_rows:
        database.batch(goal_rows)
    goal = _plan_strength_settings(database, plan_id)["strength_goal"]

    change = change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)

    added = _added(database, plan_id)
    assert change["added"] == len(added) == 2
    assert {row["session_type"] for row in added} == {"legs", "upper_core"}, added
    assert {row["session_type"]: row["steps_json"] for row in added} == expected
    assert change["fillNeeded"] is fill_needed
    assert {row["strength_goal"] for row in added} == {goal}  # each new day is tagged with the plan's goal


# A full-size leg workout (written before leg days were always light) is never copied: an older light one is, else
# the new leg day waits for the fill, which writes it light.
@pytest.mark.parametrize("older_legs, copied", [(LIGHT_LEGS, LIGHT_LEGS), (FULL_LEGS, None)],
                         ids=["an_older_light_one", "only_full_size_ones"])
def test_a_new_leg_day_copies_the_newest_light_leg_workout_never_a_full_size_one(backend_db, older_legs, copied):
    database = backend_db[0]
    user_id, plan_id = _seed_with_workouts(database)
    database.batch([
        ("UPDATE workouts SET steps_json = ? WHERE steps_json = ?", (FULL_LEGS, SAVED_LEGS)),
        strength_workout_row(user_id, plan_id, day="2026-12-02", steps_json=older_legs, status="completed"),
    ])

    change = change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)

    [legs] = [row for row in _added(database, plan_id) if row["session_type"] == "legs"]
    assert (legs["steps_json"], change["fillNeeded"]) == (copied, copied is None)


def test_new_strength_days_start_from_what_she_lifted_last_time(backend_db):
    """She hit every squat rep at 8 kg on Sunday's leg day: the copy on the new leg day is one step up."""
    database = backend_db[0]
    user_id, plan_id = _seed_with_workouts(database, upper_core=False)
    refresh_exercise_catalog(database, user_id, LIBRARY, OWNED, MONDAY_10AM)
    database.execute("UPDATE workouts SET steps_json = ? WHERE plan_id = ? AND scheduled_date = '2026-12-06'",
                     (LIGHT_LEGS, plan_id))
    [done] = database.execute("SELECT id FROM workouts WHERE plan_id = ? AND scheduled_date = '2026-12-06'", (plan_id,))
    save_sets(database, user_id, done["id"], "2026-12-06", squat_sets())
    counting = CountingDatabase(database)

    change_strength_days(counting, user_id, 2, MONDAY_10AM, limits_exempt=True)

    [legs] = [row for row in _added(database, plan_id) if row["session_type"] == "legs"]
    assert planned_sets(legs["steps_json"], 202) == [(9, 10)] * 2
    assert counting.calls == 6  # the change's 3, then the next weights' upcoming days, all they depend on, the save


def test_new_strength_days_never_copy_a_workout_from_her_other_plans(backend_db):
    # An earlier (finished) plan's upper/core workout must not reach this plan: its new upper/core day waits
    database = backend_db[0]
    user_id, plan_id = _seed_with_workouts(database, upper_core=False)
    old_plan_id = new_id()
    database.batch([
        plan_row(old_plan_id, user_id, status="finished", start_date="2026-10-05", weeks_total=4),
        strength_workout_row(user_id, old_plan_id, day="2026-10-06", focus="upper_core", title=UPPER,
                             steps_json="old plan upper", status="completed"),
    ])

    change = change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)

    assert {row["session_type"]: row["steps_json"] for row in _added(database, plan_id)} == {
        "legs": SAVED_LEGS, "upper_core": None}
    assert change["fillNeeded"] is True


# [A1] On a 20-min plan, a day added in the app copies only a workout written for 20 min, and records 20, so a later
# day copies it too; workouts saved for another length (30) are never copied: the day waits for the coach.
@pytest.mark.parametrize("saved_minutes, expected, fill_needed", [
    (20, {"legs": SAVED_LEGS, "upper_core": "upper newer"}, False),
], ids=["saved_for_her_length"])
def test_new_strength_days_copy_only_a_workout_written_for_the_plans_session_length(
        backend_db, saved_minutes, expected, fill_needed):
    database = backend_db[0]
    user_id, plan_id = _seed_with_workouts(database)
    database.batch([
        ("UPDATE plans SET strength_session_minutes = 20 WHERE id = ?", (plan_id,)),
        ("UPDATE workouts SET planned_duration_seconds = ? WHERE type = 'strength' AND plan_id = ?",
         (saved_minutes * 60, plan_id)),
    ])

    change = change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)

    added = _added(database, plan_id)
    assert {row["session_type"]: row["steps_json"] for row in added} == expected
    assert change["fillNeeded"] is fill_needed
    assert {row["planned_duration_seconds"] for row in database.execute(
        "SELECT planned_duration_seconds FROM workouts WHERE type = 'strength' AND plan_id = ? AND status = 'planned'"
        " AND scheduled_date >= ?", (plan_id, FIRST_DAY))} == {20 * 60}


# A new session length is saved on the plan; each upcoming day keeps its old workout until the fill job rewrites
# it, and the job is needed only when a day from the earliest change day on holds a workout for another length
# (today's day is past the change window, so it never counts).
@pytest.mark.parametrize("day, session_minutes, length_changed, fill_needed", [
    ("2026-12-09", 20, True, True),  # Wed 9's 30-min workout waits for a 20-min one
], ids=["upcoming_day_at_another_length"])
def test_a_new_session_length_is_saved_and_asks_for_upcoming_days_written_for_another_length(
        backend_db, day, session_minutes, length_changed, fill_needed):
    database = backend_db[0]
    user_id, plan_id = _seed_with_workouts(database)
    database.batch([strength_workout_row(user_id, plan_id, day=day, focus="upper_core", title=UPPER,
                                         steps_json="upper 30 min")])  # written for the default 30

    change = change_strength_days(database, user_id, 1, MONDAY_10AM, session_minutes=session_minutes,
                                  limits_exempt=True)

    assert (change["sessionMinutes"], change["lengthChanged"], change["fillNeeded"]) == (
        session_minutes, length_changed, fill_needed)
    assert database.execute("SELECT strength_session_minutes FROM plans WHERE id = ?", (plan_id,)) == [
        {"strength_session_minutes": session_minutes}]
    assert database.execute("SELECT steps_json FROM workouts WHERE type = 'strength' AND plan_id = ? AND scheduled_date = ?"
                            " AND status = 'planned'", (plan_id, day)) == [{"steps_json": "upper 30 min"}]


# [A4] More days and a new length in one save: the new days are for the new length, so they never copy the plan's
# workouts written for the old one (30); they wait for the fill job like the upcoming days at the old length.
def test_days_added_with_a_new_session_length_never_copy_a_workout_written_for_the_old_length(backend_db):
    database = backend_db[0]
    user_id, plan_id = _seed_with_workouts(database)  # saved for the default 30

    change = change_strength_days(database, user_id, 2, MONDAY_10AM, session_minutes=20, limits_exempt=True)

    added = _added(database, plan_id)
    assert change["added"] == len(added) == 2
    assert [row["steps_json"] for row in added] == [None, None]
    assert {row["planned_duration_seconds"] for row in database.execute(
        "SELECT planned_duration_seconds FROM workouts WHERE type = 'strength' AND plan_id = ? AND status = 'planned'"
        " AND steps_json IS NULL", (plan_id,))} == {20 * 60}
    assert (change["lengthChanged"], change["fillNeeded"]) == (True, True)


def _days_without_exercises(database, plan_id):
    return bool(database.execute("SELECT id FROM workouts WHERE type = 'strength' AND plan_id = ?"
                                 " AND status = 'planned' AND steps_json IS NULL", (plan_id,)))


def _empty_upper_core_on_wednesday(database):
    user_id, plan_id = _seed_with_workouts(database)
    database.batch([strength_workout_row(user_id, plan_id, day="2026-12-09", focus="upper_core", title=UPPER)])
    return user_id, plan_id


# [A2] fillNeeded is read inside the save's own batch, after the save copies the plan's workouts onto days that need
# one: it says whether the saved plan still has a planned day without exercises, plan-wide (the fill job's own query).
@pytest.mark.parametrize("seed, strength_days, needed", [
    (_seed, 0, True),  # Mon 7 (before the earliest change day) stays planned and empty
    (_empty_upper_core_on_wednesday, 1, False),  # the kept empty day copies the plan's upper/core workout
], ids=["past_empty_day_outside_the_window", "empty_day_kept_gets_a_copy"])
def test_fill_needed_matches_the_saved_plans_days_without_exercises(backend_db, seed, strength_days, needed):
    database = backend_db[0]
    user_id, plan_id = seed(database)

    change = change_strength_days(database, user_id, strength_days, MONDAY_10AM, limits_exempt=True)

    assert change["fillNeeded"] is needed
    assert _days_without_exercises(database, plan_id) is needed


# [A3] Only her own running jobs refuse the change, and one stopped past 16 minutes no longer does.
@pytest.mark.parametrize("set_up", [
    lambda database, user_id, other_id, plan_id: plan_generation_runs.start_run(database, other_id, {}, MONDAY_10AM,
                                                                                limits_exempt=True),
    lambda database, user_id, other_id, plan_id: database.batch([
        plan_row(other_plan := new_id(), other_id), running_check_in_row(other_id, other_plan, MONDAY_10AM)]),
], ids=["another_persons_build", "another_persons_check_in"])
def test_a_job_that_is_not_hers_or_has_stopped_never_refuses_a_strength_days_change(backend_db, set_up):
    database = backend_db[0]
    user_id, plan_id = _seed(database)
    other_id = new_user(database)
    set_up(database, user_id, other_id, plan_id)

    change = change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)

    assert change["added"] == 3


# [A4] The plan's last day moves with its runs: a resume that moved runs past `weeks_total` gives that week strength
# days too, while runs of her other plans never stretch this one.
def test_strength_days_reach_a_plan_week_a_resume_moved_runs_into_but_never_another_plans_weeks(backend_db):
    database = backend_db[0]
    user_id, plan_id = _seed_gym_owner(
        database, {"day": "2026-12-10"}, {"day": "2026-12-17"}, start_date="2026-12-07", weeks_total=1)
    other_plan = new_id()
    database.batch([plan_row(other_plan, user_id, status="finished", start_date="2026-12-07", weeks_total=6),
                    workout_row(user_id, other_plan, day="2026-12-31")])

    change = change_strength_days(database, user_id, 1, MONDAY_10AM, limits_exempt=True)

    days = [row["scheduled_date"] for row in _strength(database, plan_id)]
    assert change["added"] == 2 and len(days) == 2, days
    assert FIRST_DAY <= days[0] <= "2026-12-13" and "2026-12-14" <= days[1] <= "2026-12-20", days


# Weeks a goal-date move adds (a pace change or a check-in) get the plan's strength days a week, placed as in the app
# around the runs the save is about to write (not yet in the database), each copying the plan's newest live workout
# of its focus. The added weeks (Mon 28 Dec to Sun 10 Jan) run Mon to Wed.
ADDED_RUNS = {date(2026, 12, 28) + timedelta(days=offset) for offset in (0, 1, 2, 7, 8, 9)}


# Even with a light leg workout to copy, a free day beside one of the save's runs (its kind not read) is upper & core.
@pytest.mark.parametrize("strength_days, legs, expected", [
    (2, FULL_LEGS, [("2026-12-31", "upper_core", "upper newer"), ("2027-01-02", "legs", None),
                    ("2027-01-07", "upper_core", "upper newer"), ("2027-01-09", "legs", None)]),
    (2, LIGHT_LEGS, [("2026-12-31", "upper_core", "upper newer"), ("2027-01-02", "legs", LIGHT_LEGS),
                     ("2027-01-07", "upper_core", "upper newer"), ("2027-01-09", "legs", LIGHT_LEGS)]),
    (0, LIGHT_LEGS, []),
], ids=["full_size_legs_left_to_the_fill", "light_legs_copied", "no_strength_days"])
def test_weeks_a_goal_date_move_adds_get_her_strength_days_away_from_its_runs_with_a_copied_workout(
        backend_db, strength_days, legs, expected):
    database = backend_db[0]
    user_id, plan_id = _seed_gym_owner(database, start_date="2026-11-30", weeks_total=4,
                                       strength_days_per_week=strength_days)
    database.batch(saved_strength_workout_rows(user_id, plan_id))
    database.execute("UPDATE workouts SET steps_json = ? WHERE steps_json = ?", (legs, SAVED_LEGS))
    plan = read_active_plan(database, user_id)

    statements = strength_schedule.added_weeks_strength_statements(
        database, user_id, plan, date(2026, 12, 28), date(2027, 1, 10), ADDED_RUNS, "2026-12-09T11:00:00+00:00")
    if statements:
        database.batch(statements)

    added = [row for row in _strength(database, plan_id) if row["scheduled_date"] >= "2026-12-28"]
    assert [(row["scheduled_date"], row["session_type"], row["steps_json"]) for row in added] == expected
    assert {(row["status"], strength_focus(row["title"]) == row["session_type"]) for row in added} <= {("planned", True)}


def test_strength_days_without_her_own_speediance_login_are_refused_but_none_is_always_allowed(backend_db):
    # [A3] No Gym Monster: another person's Speediance login (a partner on the same GM2) doesn't count as hers.
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, *_runs(), start_date="2026-11-30", weeks_total=4)
    store_login(database, new_user(database), "speediance", STORED_SPEEDIANCE)

    for session_minutes in (None, 20):
        with pytest.raises(StrengthDaysError) as refused:
            change_strength_days(database, user_id, 1, MONDAY_10AM, session_minutes, limits_exempt=True)
        assert refused.value.code == "gym_not_connected"
    assert (_strength(database, plan_id), _saved_count(database, plan_id)) == ([], 0)

    none = change_strength_days(database, user_id, 0, MONDAY_10AM, 20, limits_exempt=True)
    assert (none["added"], none["removed"]) == (0, 0)
    assert database.execute("SELECT strength_session_minutes FROM plans WHERE id = ?", (plan_id,)) == [
        {"strength_session_minutes": 20}]


def test_a_strength_change_claims_a_place_only_when_it_needs_the_coach_and_at_her_limit_saves_nothing(backend_db):
    database = backend_db[0]
    user_id, plan_id = _seed(database)
    database.execute("UPDATE workouts SET steps_json = 'upper', planned_duration_seconds = 1800"
                     " WHERE type = 'strength' AND plan_id = ?", (plan_id,))
    # Nothing for the coach to write: no place used.
    unchanged = change_strength_days(database, user_id, 1, MONDAY_10AM, limits_exempt=False)
    assert (unchanged["fillNeeded"], usage_kinds(database, user_id)) == (False, [])

    take_places(database, user_id, ("check_in", "pace_change", "check_in"), MONDAY_10AM)
    shorter = change_strength_days(database, user_id, 1, MONDAY_10AM, session_minutes=20, limits_exempt=False)
    assert shorter["fillNeeded"]
    assert usage_kinds(database, user_id)[-1] == ("strength_fill", shorter["claimId"])

    # Her 5th coach job in 30 days: refused, and neither the length nor any day changes.
    days = _strength(database, plan_id)
    with refused_at_limit("coach_job_limit", "2027-01-03"):
        change_strength_days(database, user_id, 2, MONDAY_10AM, session_minutes=45, limits_exempt=False)
    assert _strength(database, plan_id) == days
    assert database.execute("SELECT strength_session_minutes FROM plans WHERE id = ?", (plan_id,)) == [
        {"strength_session_minutes": 20}]
    assert len(usage_kinds(database, user_id)) == 4


# Switching back copies the sent leg day's running workout onto the upcoming leg day only when it's light: a full-size
# one could land beside an easy run moved there meanwhile, so that day waits for the fill job, which writes it light.
@pytest.mark.parametrize("sent_legs, legs_copied", [(LIGHT_LEGS, True), (FULL_LEGS, False)],
                         ids=["light_legs_copied", "full_size_legs_left_to_the_fill"])
def test_changing_only_the_strength_goal_keeps_every_strength_day_and_rewrites_only_upcoming_unsent_days(
        backend_db, sent_legs, legs_copied):
    # Monday 7 Dec, 10:00 Melbourne: the earliest change day is Tue 8. Done days before it (`saved_strength_workout_rows`),
    # today's day (Mon 7), a day already sent to the GM2 (Thu 10) and two upcoming days (Wed 9, Sun 13), all written
    # for `running`.
    database = backend_db[0]
    user_id, plan_id = _seed_with_workouts(database)
    database.batch([
        ("UPDATE plans SET strength_days_per_week = 2 WHERE id = ?", (plan_id,)),
        strength_workout_row(user_id, plan_id, day="2026-12-07", focus="upper_core", title=UPPER,
                             steps_json="upper today"),
        strength_workout_row(user_id, plan_id, day="2026-12-09", focus="upper_core", title=UPPER,
                             steps_json="upper upcoming"),
        strength_workout_row(user_id, plan_id, day="2026-12-10", steps_json=sent_legs, strength_id=(sent := new_id())),
        strength_workout_row(user_id, plan_id, day="2026-12-13", steps_json="legs upcoming"),
        *strength_push_rows(user_id, sent, "2026-12-10"),
        ("UPDATE workouts SET steps_json = ? WHERE steps_json = ?", (sent_legs, SAVED_LEGS)),
        ("UPDATE workouts SET strength_goal = 'running' WHERE type = 'strength' AND steps_json IS NOT NULL", ()),
    ])
    before = _strength(database, plan_id)

    # No workout for tone anywhere: each day keeps its exercises until the fill job writes new ones, and the change
    # takes one place for that job.
    tone = strength_schedule.change_strength_goal(database, user_id, "tone", MONDAY_10AM, limits_exempt=False)

    assert (tone["changed"], tone["firstDay"], tone["fillNeeded"]) == (True, "2026-12-08", True)
    assert usage_kinds(database, user_id) == [("strength_fill", tone["claimId"])]
    assert _strength(database, plan_id) == before
    assert _plan_strength_settings(database, plan_id) == {
        "strength_goal": "tone", "strength_days_per_week": 2, "strength_session_minutes": 30}

    # The same goal again (a second tap): nothing written, no place.
    same = strength_schedule.change_strength_goal(database, user_id, "tone", MONDAY_10AM, limits_exempt=False)
    assert (same["changed"], same["fillNeeded"]) == (False, False)
    assert len(usage_kinds(database, user_id)) == 1
    assert _strength(database, plan_id) == before

    # The fill job then wrote tone workouts on the upcoming days; switching back reuses the plan's newest running
    # workout of each focus (today's upper/core, the sent leg day), free: no place, no job. Today's, done and sent
    # days never change. Why the replaced weights were set goes with them; a day that keeps its workout keeps it.
    database.execute("UPDATE workouts SET steps_json = session_type || ' tone', strength_goal = 'tone',"
                     " strength_progress_json = '{}'"
                     " WHERE type = 'strength' AND plan_id = ? AND status = 'planned'"
                     " AND scheduled_date IN ('2026-12-09', '2026-12-13')",
                     (plan_id,))
    back = strength_schedule.change_strength_goal(database, user_id, "running", MONDAY_10AM, limits_exempt=False)

    assert (back["changed"], back["fillNeeded"]) == (True, not legs_copied)
    assert len(usage_kinds(database, user_id)) == (1 if legs_copied else 2)
    copied = {"2026-12-09": ("upper today", "running"),
              "2026-12-13": (sent_legs, "running") if legs_copied else ("legs tone", "tone")}
    assert _strength(database, plan_id) == [
        {**row, "steps_json": copied[row["scheduled_date"]][0], "strength_goal": copied[row["scheduled_date"]][1]}
        if row["scheduled_date"] in copied and row["status"] == "planned" else row for row in before]
    stale = database.execute("SELECT scheduled_date FROM workouts WHERE strength_progress_json = '{}'")
    assert [row["scheduled_date"] for row in stale] == ([] if legs_copied else ["2026-12-13"])
    assert _plan_strength_settings(database, plan_id)["strength_goal"] == "running"

    # Refusals save nothing.
    after = (_strength(database, plan_id), _plan_strength_settings(database, plan_id))
    refusals = [("bad_goal", lambda: None, "bulk")]
    refusals += [(code, set_up, "tone") for code, set_up in busy_plan_refusals(database, user_id, plan_id, MONDAY_10AM)]
    for code, set_up, goal in refusals:
        set_up()
        with pytest.raises(StrengthDaysError) as refused:
            strength_schedule.change_strength_goal(database, user_id, goal, MONDAY_10AM, limits_exempt=False)
        assert refused.value.code == code
        assert (_strength(database, plan_id), _plan_strength_settings(database, plan_id)) == after, code


def test_a_strength_goal_change_at_her_limit_or_after_a_pause_meanwhile_saves_nothing(backend_db):
    # [A1] Her 5th coach job in 30 days: a goal change that needs the coach is refused by the limit and neither the
    # goal nor any day changes. [A2] A pause landing between the change's read and its save: refused as paused, and
    # nothing saved, no place taken.
    database = backend_db[0]
    user_id, plan_id = _seed_with_workouts(database)
    database.execute("UPDATE workouts SET strength_goal = 'running' WHERE type = 'strength' AND plan_id = ?",
                     (plan_id,))
    database.execute(*strength_workout_row(user_id, plan_id, day="2026-12-09", focus="upper_core", title=UPPER,
                                           steps_json="upper upcoming", strength_goal="running"))
    before = (_strength(database, plan_id), _plan_strength_settings(database, plan_id))

    take_places(database, user_id, ("check_in", "pace_change", "check_in", "pace_change"), MONDAY_10AM)
    with refused_at_limit("coach_job_limit", "2027-01-02"):
        strength_schedule.change_strength_goal(database, user_id, "tone", MONDAY_10AM, limits_exempt=False)
    assert (_strength(database, plan_id), _plan_strength_settings(database, plan_id)) == before
    assert len(usage_kinds(database, user_id)) == 4

    racing = RacingDatabase(database, (
        "UPDATE plans SET status = 'paused', paused_on = '2026-12-07' WHERE id = ?", (plan_id,)))
    with pytest.raises(StrengthDaysError) as refused:
        strength_schedule.change_strength_goal(racing, user_id, "tone", MONDAY_10AM, limits_exempt=True)
    assert refused.value.code == "no_active_plan"
    assert (_strength(database, plan_id), _plan_strength_settings(database, plan_id)) == before


def _seed_tone_weeks(database, **plan_overrides):
    """Three plan weeks from 30 Nov, weeks 2 and 3 with runs Tue (easy), Thu (easy, then intervals), Sat (easy)
    and Sun (long); upper/core days Mon 7 (today), Wed 9, Fri 11, Wed 16 and Fri 18, written for `running`."""
    runs = [{"day": day, "session_type": kind} for day, kind in {
        "2026-12-08": "easy_run", "2026-12-10": "easy_run", "2026-12-12": "easy_run", "2026-12-13": "long_easy_run",
        "2026-12-15": "easy_run", "2026-12-17": "intervals", "2026-12-19": "easy_run", "2026-12-20": "long_easy_run",
    }.items()]
    user_id, plan_id = _seed_gym_owner(database, *runs, start_date="2026-11-30", weeks_total=3, **plan_overrides)
    database.batch([strength_workout_row(user_id, plan_id, day=day, focus="upper_core", title=UPPER,
                                         steps_json=f"upper {day}", strength_goal="running")
                    for day in ("2026-12-07", "2026-12-09", "2026-12-11", "2026-12-16", "2026-12-18")])
    return user_id, plan_id


def _tone_with_leg_days(database, user_id):
    return strength_schedule.change_strength_goal(database, user_id, "tone", MONDAY_10AM, limits_exempt=False,
                                                  add_leg_days=True)


def test_switching_to_tone_turns_one_unsent_upper_core_day_a_week_into_a_light_leg_day_where_it_fits(backend_db):
    # Week 2: Wed 9 and Fri 11 both sit between easy runs, so the earliest. Week 3: both are beside the intervals.
    database = backend_db[0]
    user_id, plan_id = _seed_tone_weeks(database)
    before = _strength(database, plan_id)

    change = _tone_with_leg_days(database, user_id)

    assert (change["changed"], change["legDays"], change["fillNeeded"]) == (True, {"added": 1, "weeks": 2}, True)
    assert usage_kinds(database, user_id) == [("strength_fill", change["claimId"])]  # one place for both foci
    # Its upper-body exercises are gone, so they're never sent as Legs; every other day is as it was.
    assert _strength(database, plan_id) == [
        {**row, "session_type": "legs", "title": "Leg strength", "steps_json": None, "strength_goal": "tone"}
        if row["scheduled_date"] == "2026-12-09" else row for row in before]
    assert _plan_strength_settings(database, plan_id)["strength_goal"] == "tone"


def test_leg_days_on_a_plan_already_on_tone_copy_its_light_leg_workout_and_a_second_tap_adds_none(backend_db):
    # Wed 9 was already sent to the GM2, so Fri 11 is the one; a done leg day's light workout is copied, no coach.
    database = backend_db[0]
    user_id, plan_id = _seed_tone_weeks(database, strength_goal="tone")
    [wednesday] = [row["id"] for row in _strength(database, plan_id) if row["scheduled_date"] == "2026-12-09"]
    database.batch([
        ("UPDATE workouts SET strength_goal = 'tone' WHERE type = 'strength'", ()),
        strength_workout_row(user_id, plan_id, day="2026-12-02", steps_json=LIGHT_LEGS, strength_goal="tone",
                             status="completed"),
        *strength_push_rows(user_id, wednesday, "2026-12-09"),
    ])

    change = _tone_with_leg_days(database, user_id)

    assert (change["changed"], change["legDays"], change["fillNeeded"]) == (False, {"added": 1, "weeks": 2}, False)
    after = _strength(database, plan_id)
    assert [(row["scheduled_date"], row["steps_json"]) for row in after if row["session_type"] == "legs"] == [
        ("2026-12-02", LIGHT_LEGS), ("2026-12-11", LIGHT_LEGS)]
    assert usage_kinds(database, user_id) == []

    again = _tone_with_leg_days(database, user_id)
    assert (again["legDays"], _strength(database, plan_id)) == ({"added": 0, "weeks": 1}, after)


def test_asking_for_leg_days_again_retries_the_exercises_of_one_left_empty(backend_db):
    database = backend_db[0]
    user_id, plan_id = _seed_tone_weeks(database)
    coach_limits.release_claim(database, _tone_with_leg_days(database, user_id)["claimId"])  # its job never started
    before = _strength(database, plan_id)

    again = _tone_with_leg_days(database, user_id)

    assert (again["changed"], again["legDays"], again["fillNeeded"]) == (False, {"added": 0, "weeks": 1}, True)
    assert usage_kinds(database, user_id) == [("strength_fill", again["claimId"])]
    assert _strength(database, plan_id) == before


def test_a_leg_day_prefers_a_free_next_day_and_skips_weeks_that_have_or_turned_one_down():
    def switched(runs, *rows):
        switches, weeks = strength_schedule.plan_leg_day_switches(
            date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 13),
            {date(2026, 12, day): "easy_run" for day in runs}, [{**row, "sent": 0} for row in rows],
            "running")
        return [row["scheduled_date"] for row in switches], weeks

    wednesday, friday = _row(9, "upper_core"), _row(11, "upper_core")
    assert switched({8, 10}, wednesday, friday) == (["2026-12-11"], 1)
    assert switched({8, 10}, wednesday, _row(11, "legs", "skipped")) == ([], 0)
    assert switched({8, 10}, wednesday, _row(7, "legs", "completed")) == ([], 0)
    assert switched({13}, _row(7, "upper_core"), _row(9, "upper_core", "completed")) == ([], 0)
    assert switched({10}, _row(6, "legs"), _row(8, "upper_core")) == (["2026-12-08"], 1)


@pytest.mark.parametrize("meanwhile", [
    "UPDATE workouts SET session_type = 'intervals' WHERE scheduled_date = '2026-12-10'",
    "UPDATE workouts SET scheduled_date = '2026-12-09' WHERE scheduled_date = '2026-12-12'",
    "UPDATE workouts SET status = 'skipped' WHERE scheduled_date = '2026-12-09'",
    "UPDATE workouts SET session_type = 'legs' WHERE scheduled_date = '2026-12-11'",
    "INSERT INTO strength_push_history (id, user_id, scheduled_date, name, plan_hash, version, status, created_at)"
    " SELECT id, user_id, scheduled_date, 'Upper-Core', 'hash', 1, 'sent', '' FROM workouts"
    " WHERE scheduled_date = '2026-12-09'",
], ids=["a_hard_run_beside_it", "a_run_on_its_day", "she_skipped_it", "another_leg_day_that_week", "sent_to_the_gm2"])
def test_a_plan_changed_while_leg_days_save_saves_nothing_goal_included(backend_db, meanwhile):
    database = backend_db[0]
    user_id, plan_id = _seed_tone_weeks(database)
    with pytest.raises(StrengthDaysError) as refused:
        _tone_with_leg_days(RacingDatabase(database, (meanwhile, ())), user_id)
    assert refused.value.code == "plan_changed"
    assert _plan_strength_settings(database, plan_id)["strength_goal"] == "running"
    assert "Leg strength" not in {row["title"] for row in _strength(database, plan_id)}
    assert usage_kinds(database, user_id) == []


def test_leg_days_avoid_a_hard_run_done_today_on_the_plan_this_one_replaced(backend_db):
    # Today's intervals belong to the old plan: Tue 8 (a run
    # the day after too) can't be the leg day, Sat 12 (no run beside it) can.
    database = backend_db[0]
    user_id, plan_id = _seed_gym_owner(database, {"day": "2026-12-09", "session_type": "easy_run"},
                                       start_date="2026-12-07", weeks_total=1, strength_goal="tone")
    old_plan_id = new_id()
    database.batch([
        plan_row(old_plan_id, user_id, status="replaced"),
        workout_row(user_id, old_plan_id, day="2026-12-07", session_type="intervals", status="completed"),
        *(strength_workout_row(user_id, plan_id, day=day, focus="upper_core", title=UPPER, steps_json="upper",
                               strength_goal="tone") for day in ("2026-12-08", "2026-12-12")),
    ])

    assert _tone_with_leg_days(database, user_id)["legDays"] == {"added": 1, "weeks": 1}
    assert [row["scheduled_date"] for row in _strength(database, plan_id) if row["session_type"] == "legs"] == [
        "2026-12-12"]


def test_a_full_body_day_is_a_leg_day_that_copies_only_a_full_body_workout(backend_db):
    """Full body is stored as a leg day, so every leg rule holds it, but its kind comes from its title: it never takes
    the plan's leg workout, nor a leg day its full-body one."""
    database = backend_db[0]
    user_id, plan_id = _seed_gym_owner(database, start_date="2026-11-30", weeks_total=2)
    full_body = LIGHT_LEGS.replace("Legs and glutes", "Full body")
    database.batch([
        strength_workout_row(user_id, plan_id, day="2026-12-01", title="Full body strength", steps_json=full_body,
                             status="completed"),
        strength_workout_row(user_id, plan_id, day="2026-12-04", steps_json=LIGHT_LEGS, status="completed"),
    ])

    change = change_strength_days(database, user_id, 2, MONDAY_10AM, limits_exempt=True)

    assert change["fillNeeded"] is False
    assert {(row["title"], row["session_type"], row["steps_json"]) for row in _added(database, plan_id)} == {
        ("Full body strength", "legs", full_body), ("Leg strength", "legs", LIGHT_LEGS)}
