"""Plan weeks and saving moved runs (`backend/planned_workouts.py`).

Seams: `plan_week(start, day)`, week 1 being the 7 days from the plan's start; `replace_all_or_fail` with
`guarded_copy_insert` in one `database.batch`, all or nothing on both back ends.
"""

import sqlite3
from datetime import date

import pytest

from backend import db
from backend.planned_workouts import guarded_copy_insert, plan_week, read_workout_for_copy, replace_all_or_fail
from tests.support.core_rows import new_id, seed_user_with_plan, workout_row

START = date(2026, 11, 23)  # a Monday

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
        workout_row(user_id, plan_id, day="2026-12-03", workout_id="thu", planned_duration_s=1800),
        workout_row(user_id, plan_id, day="2026-12-05", workout_id="sat", title="Long run", type="long"),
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
    database.execute("UPDATE workouts SET status = 'done' WHERE id = 'sat'")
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
        "SELECT scheduled_date, title, planned_duration_s, status FROM workouts WHERE adjustment_id = ?"
        " ORDER BY scheduled_date", (adjustment_id,))
    assert copies == [
        {"scheduled_date": "2026-12-04", "title": "Easy run", "planned_duration_s": 1800, "status": "planned"},
        {"scheduled_date": "2026-12-06", "title": "Long run", "planned_duration_s": None, "status": "planned"},
    ]
