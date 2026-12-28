"""Planned workouts (`backend/planned_workouts.py`): which plan week a date falls in, saved watch steps read back,
live skipped runs, and saving moved runs.

Seams: `plan_week(start, day)`, week 1 being the 7 days from the plan's start; `parse_steps` and `planned_minutes`;
the skipped read (`read_skipped_workouts`); `replace_all_or_fail` with `guarded_copy_insert` in
one `database.batch`, all or nothing.
"""

import json
import sqlite3
from datetime import date

import pytest

from backend import db
from backend.planned_workouts import (
    guarded_copy_insert, parse_steps, plan_week, planned_minutes, read_ad_hoc_workouts, read_day_workouts,
    read_done_runs, read_held_workouts, read_planned_workouts, read_plan_workouts, read_skipped_workouts, read_taken_days, read_week_baseline, WEEK_BASELINE_KEYS, read_workout_for_copy, replace_all_or_fail,
    save_app_change, week_level,
)
from tests.support.database import CountingDatabase
from tests.support.core_rows import adjustment_row, new_id, plan_row, seed_user_with_plan, user_row, watch_walk_row
from tests.support.core_rows import strength_workout_row, workout_row
from tests.support.fake_coros_api import walk_then_run_steps

START = date(2026, 11, 23)  # a Monday
TUESDAY_NIGHT = "2026-11-17T11:00:00+00:00"  # the nightly check of Tuesday 2026-11-17 (22:00 Melbourne)

PLAN_WEEK_CASES = {
    "start_date": (date(2026, 11, 23), 1),
    "seventh_day": (date(2026, 11, 29), 1),
    "eighth_day": (date(2026, 11, 30), 2),
    "a_later_week": (date(2027, 1, 12), 8),
    "day_before_the_start": (date(2026, 11, 22), 0),
}


@pytest.mark.parametrize("day, week", PLAN_WEEK_CASES.values(), ids=PLAN_WEEK_CASES)
def test_a_date_falls_in_the_plan_week_counted_in_7_days_from_the_start(day, week):
    assert plan_week(START, day) == week


def test_a_guarded_replace_moves_every_run_or_rolls_back_everything_when_one_is_no_longer_planned(backend_db):
    # [A1] replace_all_or_fail + guarded_copy_insert: all rows replaced and copied under one adjustment, or none.
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    database.batch([
        workout_row(user_id, plan_id, day="2026-12-03", workout_id="thu", planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-12-05", workout_id="sat", title="Long run", session_type="long_easy_run"),
    ])

    def move_statements(adjustment_id):
        # Both runs move a day later, onto free days, so only the replace guard can stop the batch.
        statements = replace_all_or_fail(["thu", "sat"], adjustment_id, user_id, plan_id, "reschedule",
                                         "Moved Thu and Sat in the app.", "2026-12-01T10:00:00+00:00")
        for workout_id, day in (("thu", "2026-12-04"), ("sat", "2026-12-06")):
            row = read_workout_for_copy(database, user_id, workout_id)
            statements.append(guarded_copy_insert(row, user_id, plan_id, adjustment_id, day, "Moved.",
                                                  "2026-12-01T10:00:00+00:00"))
        return statements

    def state():
        rows = database.execute("SELECT id, scheduled_date, title, status FROM workouts ORDER BY id")
        return [tuple(r.values()) for r in rows], database.execute("SELECT id, kind, source FROM adjustments")

    # The nightly check saved Saturday done meanwhile: the batch fails and nothing changes.
    database.execute("UPDATE workouts SET status = 'completed' WHERE id = 'sat'")
    before = state()
    with pytest.raises((sqlite3.IntegrityError, db.TursoSqlError)):
        database.batch(move_statements(new_id()))
    assert state() == before

    # Both still planned: both replaced, one adjustment, a planned copy of each on its new day.
    database.execute("UPDATE workouts SET status = 'planned' WHERE id = 'sat'")
    adjustment_id = new_id()
    database.batch(move_statements(adjustment_id))
    assert [r["status"] for r in database.execute("SELECT status FROM workouts WHERE id IN ('thu', 'sat')")] == [
        "replaced", "replaced"]
    assert database.execute("SELECT kind, source, used_ai FROM adjustments") == [
        {"kind": "reschedule", "source": "app_edit", "used_ai": 0}]
    copies = database.execute(
        "SELECT scheduled_date, title, planned_duration_seconds, status FROM workouts WHERE adjustment_id = ?"
        " ORDER BY scheduled_date", (adjustment_id,))
    assert copies == [
        {"scheduled_date": "2026-12-04", "title": "Easy run", "planned_duration_seconds": 1800, "status": "planned"},
        {"scheduled_date": "2026-12-06", "title": "Long run", "planned_duration_seconds": None, "status": "planned"},
    ]


# [A1] A run she added by distance has metres and no minutes: the watch sync still sends it, and every reader that
# measures it falls back to its planned km (planned_minutes None, not 0).
_EASY = {"name": "Easy run", "intensity_low": 100, "intensity_high": 135}
STEP_CASES = {
    "distance_only": ([dict(_EASY, duration_meters=5000)], 0, None),
    "distance_in_a_repeat_group": ([{"repeat": 4, "steps": [dict(_EASY, duration_meters=400)]}], 0, None),
    "timed_still_counts_its_minutes": ([dict(_EASY, duration_minutes=30)], 30, 30),
    "time_and_distance_counts_the_minutes": ([dict(_EASY, duration_minutes=10), dict(_EASY, duration_meters=1000)],
                                             10, 10),
    "zero_metres_is_nothing": ([dict(_EASY, duration_meters=0)], None, None),
    "metres_as_text_is_unreadable": ([dict(_EASY, duration_meters="5000")], None, None),
    "a_step_with_no_length_is_unreadable": ([dict(_EASY, duration_meters=5000), _EASY], None, None),
}


@pytest.mark.parametrize("steps, parsed_minutes, minutes", STEP_CASES.values(), ids=STEP_CASES)
def test_distance_steps_parse_with_no_minutes_so_the_run_is_measured_on_its_planned_km(steps, parsed_minutes, minutes):
    steps_json = json.dumps(steps)

    parsed = parse_steps(steps_json)

    assert (parsed[1] if parsed else None) == parsed_minutes
    if parsed:
        assert parsed[0] == steps
    assert planned_minutes({"steps_json": steps_json, "planned_duration_seconds": None}) == minutes


# 12.4 min, 10.4 running
PART_MINUTE_RUN = {"steps_json": json.dumps(walk_then_run_steps(2, 10.4)), "planned_duration_seconds": None}
WEEK_LEVEL_CASES = {
    "nothing_planned_is_all_zero": (
        [],
        {"longest_run_min": 0, "week_total_min": 0, "longest_run_run_min": 0, "week_total_run_min": 0}),
}


@pytest.mark.parametrize("rows, level", WEEK_LEVEL_CASES.values(), ids=WEEK_LEVEL_CASES)
def test_a_plan_weeks_level_counts_each_run_in_whole_minutes_then_adds_them(rows, level):
    assert week_level(rows) == level


def test_the_restart_and_pace_baseline_on_part_minute_runs_counts_whole_minutes_per_run(backend_db):
    """Whole minutes per run, then added, as the hold week and the coach's checks count: 36 and 30, not the 37 and
    31 that rounding the raw sum would give."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(
        database, *[dict(day=day, steps_json=PART_MINUTE_RUN["steps_json"])
                    for day in ("2026-11-16", "2026-11-18", "2026-11-20")])
    plan = {"id": plan_id, "start_date": "2026-11-16"}

    baseline = read_week_baseline(database, user_id, plan, date(2026, 11, 16), date(2026, 11, 23))

    assert {key: baseline[key] for key in WEEK_BASELINE_KEYS} == {
        "longest_run_min": 12, "week_total_min": 36, "longest_run_run_min": 10, "week_total_run_min": 30}


def _level_week_rows(database, user_id, plan_id):
    """The week of 2026-11-16's plan rows as a week's level reads them (`moved_copy` included)."""
    return read_plan_workouts(database, user_id, plan_id, "2026-11-16", "2026-11-22", with_moved_copy=True)


def test_a_run_the_missed_run_rule_moved_counts_once_in_its_weeks_level(backend_db):
    """The nightly check's plain-code move (a 'nightly' no-AI 'missed' or 'skip' adjustment) leaves the original
    missed or skipped and adds a planned copy: the week's level counts that run once, for the hold week, restart
    weeks and pace changes alike. Three 30-min runs, two of them moved (one missed, one skipped): 90 minutes, not 150."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    moves = [(new_id(), kind) for kind in ("missed", "skip")]
    run = dict(planned_duration_seconds=1800)
    database.batch([
        *[adjustment_row(adjustment_id, user_id, plan_id, "nightly", kind, created_at=TUESDAY_NIGHT)
          for adjustment_id, kind in moves],
        workout_row(user_id, plan_id, day="2026-11-16", status="missed", **run),
        workout_row(user_id, plan_id, day="2026-11-17", status="skipped", **run),
        workout_row(user_id, plan_id, day="2026-11-18", adjustment_id=moves[0][0], **run),
        workout_row(user_id, plan_id, day="2026-11-19", adjustment_id=moves[1][0], **run),
        workout_row(user_id, plan_id, day="2026-11-21", **run),
    ])
    plan = {"id": plan_id, "start_date": "2026-11-16"}
    once = {"longest_run_min": 30, "week_total_min": 90, "longest_run_run_min": 30, "week_total_run_min": 90}

    baseline = read_week_baseline(database, user_id, plan, date(2026, 11, 16), date(2026, 11, 23))
    rows = _level_week_rows(database, user_id, plan_id)

    assert {key: baseline[key] for key in WEEK_BASELINE_KEYS} == once
    assert week_level(rows) == once


def test_a_week_baseline_reads_the_week_and_the_runs_before_in_one_trip(backend_db):
    """The week's runs and her runs before `before_day` go together: one Turso request, not two."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    database.batch([workout_row(user_id, plan_id, day="2026-11-18", planned_duration_seconds=1800, workout_id="wed"),
                    workout_row(user_id, plan_id, day="2026-11-22", planned_duration_seconds=1800, workout_id="sun")])
    counting = CountingDatabase(database)

    baseline = read_week_baseline(counting, user_id, {"id": plan_id, "start_date": "2026-11-16"},
                                  date(2026, 11, 16), date(2026, 11, 23))

    assert counting.calls == 1
    assert baseline["longest_run_min"] == 30
    assert baseline["runs_before"] == [{"workout_id": "sun", "date": "2026-11-22"}]


def test_a_moved_run_the_nightly_check_later_eases_on_its_day_still_counts_once(backend_db):
    """An ease or hold keeps a moved run on its day: its new copy still counts once, as the missed original."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    move, ease = new_id(), new_id()
    database.batch([
        *[adjustment_row(adjustment_id, user_id, plan_id, "nightly", kind, created_at=TUESDAY_NIGHT)
          for adjustment_id, kind in ((move, "missed"), (ease, "fatigue"))],
        workout_row(user_id, plan_id, day="2026-11-16", status="missed", planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-11-18", status="replaced", adjustment_id=move, planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-11-18", adjustment_id=ease, planned_duration_seconds=1200),
        workout_row(user_id, plan_id, day="2026-11-21", planned_duration_seconds=1800),
    ])

    level = week_level(_level_week_rows(database, user_id, plan_id))

    assert (level["week_total_min"], level["week_total_run_min"]) == (60, 60)


def test_a_run_the_app_moves_onto_a_day_a_moved_copy_left_still_counts_in_its_weeks_level(backend_db):
    """[A8] The missed-run rule moved Monday's run to Wednesday; she then moved that copy to Thursday in the app, and
    Saturday's 20-min run onto the freed Wednesday. Saturday's run was never moved by the nightly check: it counts."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    move, copy_moved, sat_moved = new_id(), new_id(), new_id()
    database.batch([
        *[adjustment_row(adjustment_id, user_id, plan_id, source, kind, created_at=TUESDAY_NIGHT)
          for adjustment_id, source, kind in ((move, "nightly", "missed"), (copy_moved, "app_edit", "reschedule"),
                                              (sat_moved, "app_edit", "reschedule"))],
        workout_row(user_id, plan_id, day="2026-11-16", status="missed", planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-11-18", status="replaced", adjustment_id=move, planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-11-19", adjustment_id=copy_moved, planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-11-21", status="replaced", planned_duration_seconds=1200),
        workout_row(user_id, plan_id, day="2026-11-18", workout_id="sat", adjustment_id=sat_moved,
                    planned_duration_seconds=1200),
    ])

    [saturdays_run] = [row for row in _level_week_rows(database, user_id, plan_id)
                       if row["id"] == "sat"]

    assert not saturdays_run["moved_copy"]  # else week_level leaves her 20-min run out


def test_the_skipped_read_returns_only_live_skips_in_range_with_their_reason(backend_db):
    # [A1] The nightly check and its planner see only the user's skipped runs of an active plan in the range:
    # a paused or finished plan's skip, another user's, other statuses and days outside the range are left out.
    database, backend_name, _, _ = backend_db
    db.apply_migrations(database)
    user_id, paused_user, active, paused, finished = (new_id() for _ in range(5))

    def run(plan_id, day, status="skipped", reason="injury", user=user_id):
        return workout_row(user, plan_id, day=day, status=status,
                           **({"skip_reason": reason} if status == "skipped" else {}))

    database.batch([
        user_row(user_id), user_row(paused_user), plan_row(finished, user_id, status="finished"),
        plan_row(active, user_id), plan_row(paused, paused_user, status="paused"),
        run(active, "2026-11-24"),
        run(active, "2026-11-26", reason="too-busy"),
        run(active, "2026-11-30", reason="not-up-to-it"),  # past the range
        run(active, "2026-11-25", status="missed"),
        run(active, "2026-11-27", status="planned"),
        run(finished, "2026-11-25"),
        run(paused, "2026-11-25", user=paused_user),
    ])

    rows = read_skipped_workouts(database, user_id, "2026-11-24", "2026-11-29")

    assert [(r["plan_id"], r["scheduled_date"], r["skip_reason"]) for r in rows] == [
        (active, "2026-11-24", "injury"), (active, "2026-11-26", "too-busy")], backend_name
    assert read_skipped_workouts(database, paused_user, "2026-11-24", "2026-11-29") == [], backend_name


def test_users_for_nightly_lists_each_person_once_with_a_live_plan_or_a_coros_login_only(backend_db):
    # [A6] a person with both a live plan and a COROS login gets one night, never two (duplicate COROS writes)
    from backend.planned_workouts import list_users_for_nightly
    from tests.support.account_logins import STORED_COROS, STORED_SPEEDIANCE, store_login

    database = backend_db[0]
    db.apply_migrations(database)
    both, paused_no_login, gm2_only, replaced = new_id(), new_id(), new_id(), new_id()
    database.batch([user_row(uid) for uid in (both, paused_no_login, gm2_only, replaced)] + [
        plan_row(new_id(), both),
        plan_row(new_id(), both, status="finished"),
        plan_row(new_id(), paused_no_login, status="paused"),
        plan_row(new_id(), replaced, status="replaced"),
    ])
    store_login(database, both, "coros", STORED_COROS)
    store_login(database, both, "speediance", STORED_SPEEDIANCE)
    store_login(database, gm2_only, "speediance", STORED_SPEEDIANCE)  # a GM2 login alone has nothing to sync

    assert list_users_for_nightly(database) == sorted([both, paused_no_login])


TODAY = date(2027, 2, 1)
# What's left of the plan on TODAY → whether finish_past_plan marks it finished (B1: else a new goal is refused forever).
FINISH_CASES = {
    "a_run_still_planned_today": ({}, [("2027-02-01", "planned")], [], False),
    "a_resumed_run_past_the_target": ({}, [("2027-02-05", "planned")], [], False),
    "a_strength_day_still_planned": ({}, [], [("2027-02-03", "planned")], False),
    "a_run_she_added_still_planned": ({}, [("2027-02-03", "planned", "run")], [], False),
    "a_walk_she_added_still_planned": ({}, [("2027-02-03", "planned", "walk")], [], False),
    "her_added_walk_was_missed": ({}, [("2027-01-31", "missed", "walk")], [], True),
    "its_target_is_today": ({"target_date": "2027-02-01"}, [], [], False),
    "no_target_date": ({"target_date": None}, [], [], False),
    "paused": ({"status": "paused"}, [], [], False),
}


@pytest.mark.parametrize("plan, runs, strength_days, finished", FINISH_CASES.values(), ids=FINISH_CASES)
def test_an_active_plan_past_its_target_with_nothing_left_planned_is_marked_finished(
        backend_db, plan, runs, strength_days, finished):
    from backend.planned_workouts import finish_past_plan
    from tests.support.core_rows import strength_workout_row

    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, **{"target_date": "2027-01-31", **plan})
    database.batch([workout_row(user_id, None if added else plan_id, day=day, status=status, type=added[0] if added else "run")
                    for day, status, *added in runs]
                   + [strength_workout_row(user_id, plan_id, day=day, status=status) for day, status in strength_days])
    before = database.execute("SELECT status FROM plans WHERE id = ?", (plan_id,))

    assert finish_past_plan(database, user_id, TODAY, dry_run=True) is finished
    assert database.execute("SELECT status FROM plans WHERE id = ?", (plan_id,)) == before  # a dry run writes nothing
    assert finish_past_plan(database, user_id, TODAY) is finished
    assert database.execute("SELECT status FROM plans WHERE id = ?", (plan_id,)) == (
        [{"status": "finished"}] if finished else before)


@pytest.mark.parametrize("saved_before_the_error", [True, False])
def test_an_app_change_whose_reply_is_lost_counts_as_saved_only_when_its_adjustment_is_there(
        backend_db, saved_before_the_error):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    database.execute(*workout_row(user_id, plan_id, day="2026-12-03", workout_id="thu"))
    adjustment_id = new_id()
    statements = replace_all_or_fail(["thu"], adjustment_id, user_id, plan_id, "reschedule", "Moved in the app.",
                                     "2026-12-01T10:00:00+00:00")
    row = read_workout_for_copy(database, user_id, "thu")
    statements.append(guarded_copy_insert(row, user_id, plan_id, adjustment_id, "2026-12-04", None,
                                          "2026-12-01T10:00:00+00:00"))

    class LostReply:
        """The database, but its batch's reply never arrives: after it saved, or before it reached the database."""

        def execute(self, *args):
            return database.execute(*args)

        def batch(self, statements):
            if saved_before_the_error:
                database.batch(statements)
            raise db.TursoError("Turso returned an unexpected reply")

    if saved_before_the_error:
        assert save_app_change(LostReply(), statements, adjustment_id, {"thu": "2026-12-04"}) is True
    else:
        with pytest.raises(db.TursoError):
            save_app_change(LostReply(), statements, adjustment_id, {"thu": "2026-12-04"})
        assert database.execute("SELECT status FROM workouts WHERE id = 'thu'") == [{"status": "planned"}]


def test_a_run_the_app_moved_onto_a_moved_copys_old_day_still_counts_after_the_nightly_check_eases_it(backend_db):
    """[A9] As above, then the nightly check eases Saturday's run on Wednesday: its eased row replaced her app-moved
    run, not the moved copy, so it's still a real run of the week and counts."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    move, copy_moved, sat_moved, ease = new_id(), new_id(), new_id(), new_id()
    database.batch([
        *[adjustment_row(adjustment_id, user_id, plan_id, source, kind, created_at=TUESDAY_NIGHT)
          for adjustment_id, source, kind in ((move, "nightly", "missed"), (copy_moved, "app_edit", "reschedule"),
                                              (sat_moved, "app_edit", "reschedule"), (ease, "nightly", "fatigue"))],
        workout_row(user_id, plan_id, day="2026-11-16", status="missed", planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-11-18", status="replaced", adjustment_id=move, planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-11-19", adjustment_id=copy_moved, planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-11-21", status="replaced", planned_duration_seconds=1200),
        workout_row(user_id, plan_id, day="2026-11-18", status="replaced", adjustment_id=sat_moved,
                    planned_duration_seconds=1200),
        workout_row(user_id, plan_id, day="2026-11-18", workout_id="eased", adjustment_id=ease,
                    planned_duration_seconds=1200),
    ])

    [eased_run] = [row for row in _level_week_rows(database, user_id, plan_id)
                   if row["id"] == "eased"]

    assert not eased_run["moved_copy"]  # else week_level leaves her 20-min run out


def test_a_moved_copy_the_nightly_check_eases_counts_once_on_a_day_an_earlier_app_change_left_free(backend_db):
    """[A10] Wednesday's run came from an app change (a hold, a resume or a pace change) and she then moved it to
    Friday in the app. The missed-run rule later moves Monday's run onto the freed Wednesday and a poor-recovery night
    eases it there. That app row on Wednesday was never the eased run's predecessor: the copy still counts once."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    hold, wed_moved, move, ease = new_id(), new_id(), new_id(), new_id()
    database.batch([
        *[adjustment_row(adjustment_id, user_id, plan_id, source, kind, created_at="2026-11-14T11:00:00+00:00")
          for adjustment_id, source, kind in ((hold, "app_edit", "fatigue"), (wed_moved, "app_edit", "reschedule"),
                                              (move, "nightly", "missed"), (ease, "nightly", "fatigue"))],
        workout_row(user_id, plan_id, day="2026-11-16", status="missed", planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-11-18", status="replaced", adjustment_id=hold,
                    planned_duration_seconds=1200),
        workout_row(user_id, plan_id, day="2026-11-20", adjustment_id=wed_moved, planned_duration_seconds=1200),
        workout_row(user_id, plan_id, day="2026-11-18", status="replaced", adjustment_id=move, planned_duration_seconds=1800),
        workout_row(user_id, plan_id, day="2026-11-18", adjustment_id=ease, planned_duration_seconds=1800),
    ])

    level = week_level(_level_week_rows(database, user_id, plan_id))

    # Monday's missed 30 min + Friday's 20 min; the eased copy on Wednesday is Monday's run again.
    assert (level["week_total_min"], level["week_total_run_min"]) == (50, 50)


@pytest.mark.parametrize("app_row_at, copy_flagged", [
    ("2026-11-14T03:00:00+00:00", True),  # the app's Wednesday run left the day before the missed-run move
    ("2026-11-17T23:30:00.250000+00:00", False),  # the app moved a run there after the move, and the ease took it over
], ids=["app_row_before_the_move", "app_row_after_the_move"])
def test_a_moved_copys_eased_row_follows_when_rows_were_saved_not_the_order_they_were_written_in(
        backend_db, app_row_at, copy_flagged):
    """[A11] Real saves carry their own times (app changes with microseconds, nightly ones to the second). Rows are
    written here newest first, so only their saved times say whether the app's Wednesday row came before the move."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    app, move, ease = new_id(), new_id(), new_id()
    database.batch([
        *[adjustment_row(adjustment_id, user_id, plan_id, source, kind, created_at=at)
          for adjustment_id, source, kind, at in (
              (ease, "nightly", "fatigue", "2026-11-18T11:00:00+00:00"), (app, "app_edit", "reschedule", app_row_at),
              (move, "nightly", "missed", "2026-11-17T11:00:00+00:00"))],
        workout_row(user_id, plan_id, day="2026-11-18", workout_id="eased", adjustment_id=ease,
                    planned_duration_seconds=1800, created_at="2026-11-18T11:00:00+00:00"),
        workout_row(user_id, plan_id, day="2026-11-18", status="replaced", adjustment_id=app,
                    planned_duration_seconds=1800, created_at=app_row_at),
        workout_row(user_id, plan_id, day="2026-11-18", status="replaced", adjustment_id=move,
                    planned_duration_seconds=1800, created_at="2026-11-17T11:00:00+00:00"),
        workout_row(user_id, plan_id, day="2026-11-16", status="missed", planned_duration_seconds=1800),
    ])

    [eased_run] = [row for row in _level_week_rows(database, user_id, plan_id)
                   if row["id"] == "eased"]

    assert bool(eased_run["moved_copy"]) is copy_flagged


# A skipped or missed run holds its day only while its plan is her current one (active or paused): a replaced plan's
# leftover skipped day never blocks a move on the new plan.
def test_only_the_current_plans_skipped_and_missed_days_are_taken(backend_db):
    database = backend_db[0]
    user_id, current_plan = seed_user_with_plan(
        database, {"day": "2026-11-25", "status": "skipped"}, {"day": "2026-11-26", "status": "missed"},
        start_date="2026-11-23")
    retired_plan = new_id()
    database.batch([
        plan_row(retired_plan, user_id, status="replaced", start_date="2026-11-16"),
        workout_row(user_id, retired_plan, day="2026-11-27", status="skipped"),
        workout_row(user_id, retired_plan, day="2026-11-28", status="missed"),
    ])

    assert read_taken_days(database, user_id, "2026-11-23", "2026-11-29") == {"2026-11-25", "2026-11-26"}


# A walk or hike saved from the watch is a done one-off like a stray run, and a strength day sits in the same table,
# but no running read may see either: not the rules' held days, not Today's and Plan's runs outside the plan, not a
# taken day, not Insights' done runs, not the nightly check's day, the watch's planned runs or the skipped runs.
def _day_read(database, user_id, first_day, last_day):
    return read_day_workouts(database, user_id, "2026-11-21")


@pytest.mark.parametrize("read", [read_held_workouts, read_ad_hoc_workouts, read_taken_days, read_done_runs,
                                  _day_read, read_planned_workouts, read_skipped_workouts],
                         ids=lambda read: read.__name__)
def test_a_walk_from_the_watch_or_a_strength_day_leaves_every_read_of_saved_runs_unchanged(backend_db, read):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(
        database, {"day": "2026-11-18", "status": "completed", "coros_activity_id": "plan-run", "actual_duration_seconds": 1800},
        {"day": "2026-11-21"}, {"day": "2026-11-17", "status": "skipped", "skip_reason": "too-busy"})
    database.batch([workout_row(user_id, None, day="2026-11-19", status="completed", coros_activity_id="stray-run",
                                actual_duration_seconds=1500, actual_distance_km=3.0)])
    without_walks = read(database, user_id, "2026-11-16", "2026-11-22")
    assert without_walks

    database.batch([watch_walk_row(user_id, day="2026-11-20", actual_duration_seconds=2400, actual_distance_km=3.2),
                    watch_walk_row(user_id, day="2026-11-19", actual_duration_seconds=900, actual_distance_km=1.1),
                    *[strength_workout_row(user_id, plan_id, day=day, status=status)
                      for day, status in (("2026-11-21", "planned"), ("2026-11-18", "completed"),
                                          ("2026-11-16", "skipped"), ("2026-11-22", "planned"))]])

    assert read(database, user_id, "2026-11-16", "2026-11-22") == without_walks
