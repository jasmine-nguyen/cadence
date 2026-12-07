"""Seam: `change_strength_days(database, user_id, strength_days, today, now)`: her current plan's strength days
a week, placed on free days from the earliest change day on and removed from then on, checked in the database."""

from datetime import date, datetime, timedelta, timezone

import pytest

from backend import plan_generation_runs
from backend.plan_validation import strength_focus
from backend.strength_schedule import StrengthDaysError, change_strength_days
from tests.support.core_rows import running_check_in_row, seed_user_with_plan, strength_workout_row, workout_row

TODAY = date(2026, 12, 7)  # Monday of plan week 2
MONDAY_10AM = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)  # 10:00 Melbourne: the earliest change day is Tue 8
FIRST_DAY, LAST_DAY = "2026-12-08", "2026-12-27"  # the plan's last week ends Sunday 27 Dec
WEEK_STARTS = [date(2026, 11, 30) + timedelta(weeks=week) for week in range(4)]
UPPER = "Upper body & core strength"


def _run_days():
    """Tuesday to Friday each week: week 1 done, the rest planned. Saturday to Monday are free."""
    return [(start + timedelta(days=offset)).isoformat() for start in WEEK_STARTS for offset in range(1, 5)]


def _seed(database):
    runs = [{"day": day, "status": "done" if day < "2026-12-07" else "planned"} for day in _run_days()]
    user_id, plan_id = seed_user_with_plan(database, *runs, start_date="2026-11-30", weeks_total=4,
                                           strength_days_per_week=1)
    database.batch([
        strength_workout_row(user_id, plan_id, day="2026-12-05", focus="upper_core", title=UPPER, status="done"),
        strength_workout_row(user_id, plan_id, day="2026-12-07", focus="upper_core", title=UPPER),  # before Tue 8
        strength_workout_row(user_id, plan_id, day="2026-12-14", focus="upper_core", title=UPPER),
        strength_workout_row(user_id, plan_id, day="2026-12-21", focus="upper_core", title=UPPER),
    ])
    return user_id, plan_id


def _strength(database, plan_id):
    return [dict(row) for row in database.execute(
        "SELECT scheduled_date, focus, title, status, plan_json FROM strength_workouts WHERE plan_id = ?"
        " ORDER BY scheduled_date, status", (plan_id,))]


def _saved_count(database, plan_id):
    return database.execute("SELECT strength_days_per_week FROM plans WHERE id = ?", (plan_id,))[0][
        "strength_days_per_week"]


def _assert_week_rules_hold(live, n):
    """Each week from the earliest change day has n live days, none on a run day or past the plan's end, and no
    leg day sits next to a run or another leg day."""
    runs = {date.fromisoformat(day) for day in _run_days()}
    legs = {date.fromisoformat(row["scheduled_date"]) for row in live if row["focus"] == "legs"}
    for row in live:
        day = date.fromisoformat(row["scheduled_date"])
        assert day not in runs and row["scheduled_date"] <= LAST_DAY, row
        assert strength_focus(row["title"]) == row["focus"], row
        if row["focus"] == "legs":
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

    more = change_strength_days(database, user_id, 2, TODAY, MONDAY_10AM)

    assert (more["added"], more["removed"], more["fillNeeded"]) == (3, 0, True)
    assert _saved_count(database, plan_id) == 2
    rows = _strength(database, plan_id)
    live = [row for row in rows if row["status"] in ("planned", "done")]
    _assert_week_rules_hold(live, 2)
    added = [row for row in live if row["scheduled_date"] >= FIRST_DAY and row["scheduled_date"] not in
             ("2026-12-14", "2026-12-21")]
    assert len(added) == 3 and all(row["plan_json"] is None and row["status"] == "planned" for row in added)
    assert [row["scheduled_date"] for row in live if row["scheduled_date"] < FIRST_DAY] == ["2026-12-05", "2026-12-07"]

    again = change_strength_days(database, user_id, 2, TODAY, MONDAY_10AM)
    assert (again["added"], again["removed"]) == (0, 0)
    assert _strength(database, plan_id) == rows

    fewer = change_strength_days(database, user_id, 0, TODAY, MONDAY_10AM)

    assert (fewer["added"], fewer["removed"]) == (0, 5)
    assert _saved_count(database, plan_id) == 0
    assert [(row["scheduled_date"], row["status"]) for row in _strength(database, plan_id)
            if row["status"] != "replaced"] == [("2026-12-05", "done"), ("2026-12-07", "planned")]

    before = (_strength(database, plan_id), _saved_count(database, plan_id))
    build_id = plan_generation_runs.start_run(database, user_id, {}, MONDAY_10AM)
    refusals = [
        (3, "bad_count", lambda: None),  # 4 run days leave room for 2 strength days at most
        (1, "plan_building", lambda: None),
        (1, "check_in_running", lambda: (
            plan_generation_runs.finish_run(database, build_id, "done", MONDAY_10AM),
            database.execute(*running_check_in_row(user_id, plan_id, MONDAY_10AM)))),
        (1, "no_active_plan", lambda: database.execute("UPDATE plans SET status = 'paused' WHERE id = ?", (plan_id,))),
    ]
    for count, code, set_up in refusals:
        set_up()
        with pytest.raises(StrengthDaysError) as refused:
            change_strength_days(database, user_id, count, TODAY, MONDAY_10AM)
        assert refused.value.code == code
        assert (_strength(database, plan_id), _saved_count(database, plan_id)) == before, code


def test_a_skipped_strength_day_counts_for_its_week_and_its_date_stays_free(backend_db):
    database = backend_db[0]
    user_id, plan_id = _seed(database)
    database.execute("UPDATE strength_workouts SET status = 'skipped' WHERE scheduled_date = '2026-12-14'")
    before = _strength(database, plan_id)

    change = change_strength_days(database, user_id, 1, TODAY, MONDAY_10AM)

    assert (change["added"], change["removed"]) == (0, 0)
    assert _strength(database, plan_id) == before


def test_a_run_landing_on_a_new_strength_day_while_it_saves_refuses_the_change_and_saves_nothing(
        backend_db, monkeypatch):
    from backend import strength_schedule

    database = backend_db[0]
    user_id, plan_id = _seed(database)
    before = (_strength(database, plan_id), _saved_count(database, plan_id))
    placed = strength_schedule.plan_strength_change

    def run_added_meanwhile(*args):
        change = placed(*args)
        database.batch([workout_row(user_id, None, day=change["inserts"][0]["date"])])  # she adds a run there
        return change

    monkeypatch.setattr(strength_schedule, "plan_strength_change", run_added_meanwhile)
    with pytest.raises(StrengthDaysError) as refused:
        change_strength_days(database, user_id, 2, TODAY, MONDAY_10AM)

    assert refused.value.code == "plan_changed"
    assert (_strength(database, plan_id), _saved_count(database, plan_id)) == before
