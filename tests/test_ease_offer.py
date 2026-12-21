"""Today's offer to ease the plan: which ratings count, on which plans it shows, and how a dismissal holds it back.

The route tests (`tests/test_app_api.py`) cover the wiring: Today's reply, the dismiss route, a hold or a started
pace change quieting it. Runs on both back ends (`backend_db`: local SQLite and fake Turso).
"""

from datetime import date, datetime, timezone

import pytest

from backend.ease_offer import dismiss_ease_offer, ease_offer_due
from backend.plan_overview import last_plan_day
from backend.planned_workouts import read_current_plan
from tests.support.core_rows import feedback_row, new_id, seed_user_with_plan, workout_row

MONDAY_WEEK_2 = date(2026, 12, 7)  # plan of 4 weeks from Monday 30 Nov
LAST_WEEK = date(2026, 12, 21)


@pytest.mark.parametrize(("ratings", "today", "later_run", "expected"), [
    # (day, felt, workout status, on the plan?)
    ([("2026-12-01", "hard", "done", True), ("2026-12-03", "hard", "done", True)], MONDAY_WEEK_2, None,
     True),  # 2 of 2
    ([("2026-12-01", "hard", "done", True), ("2026-12-03", "easy", "done", True)], MONDAY_WEEK_2, None,
     False),
    # A hard run before the plan started doesn't count.
    ([("2026-11-28", "hard", "done", False), ("2026-12-03", "hard", "done", True)], MONDAY_WEEK_2, None,
     False),
    # Nor does a rating on a run that isn't done.
    ([("2026-12-01", "hard", "replaced", True), ("2026-12-03", "hard", "done", True)], MONDAY_WEEK_2, None,
     False),
    # In the plan's last week there's no later week to hold...
    ([("2026-12-15", "hard", "done", True), ("2026-12-17", "hard", "done", True)], LAST_WEEK, None, False),
    # ...unless a resume moved runs past it, as the hold sees it.
    ([("2026-12-15", "hard", "done", True), ("2026-12-17", "hard", "done", True)], LAST_WEEK,
     "2026-12-29", True),
])
def test_the_offer_needs_2_hard_ratings_on_done_runs_of_this_plan_and_a_later_week_to_hold(
        backend_db, ratings, today, later_run, expected):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30", weeks_total=4)
    rows = []
    for day, felt, workout_status, on_plan in ratings:
        workout_id = new_id()
        rows += [workout_row(user_id, plan_id if on_plan else None, day=day, status=workout_status,
                             workout_id=workout_id),
                 feedback_row(user_id, workout_id, felt, note="hard hard hard")]
    if later_run:
        rows.append(workout_row(user_id, plan_id, day=later_run))
    database.batch(rows)

    plan = read_current_plan(database, user_id)
    assert ease_offer_due(database, user_id, plan, today, last_plan_day(database, plan)) is expected


def test_a_hard_run_before_a_mid_week_first_day_doesnt_count(backend_db):
    # [A10] Week 1 runs from Mon 30 Nov but she starts on Wed 2 Dec: her own hard run on Tue 1 Dec came before the plan.
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30", first_day="2026-12-02", weeks_total=4)
    rows = []
    for day, on_plan in (("2026-12-01", False), ("2026-12-03", True)):
        workout_id = new_id()
        rows += [workout_row(user_id, plan_id if on_plan else None, day=day, status="done", workout_id=workout_id),
                 feedback_row(user_id, workout_id, "hard")]
    database.batch(rows)

    plan = read_current_plan(database, user_id)
    assert ease_offer_due(database, user_id, plan, MONDAY_WEEK_2, last_plan_day(database, plan)) is False


def test_only_her_newest_3_ratings_count_and_a_dismissal_holds_it_back_until_2_more_hard_ratings(backend_db):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30", weeks_total=4)
    rated = {day: new_id() for day in ("2026-12-01", "2026-12-03", "2026-12-05", "2026-12-06", "2026-12-07")}
    # Sunday's is a run she added (a one-off): it counts too. Monday's (today's) is rated later.
    database.batch([workout_row(user_id, None if day == "2026-12-06" else plan_id, day=day, status="done",
                                workout_id=workout_id) for day, workout_id in rated.items()]
                   + [feedback_row(user_id, rated["2026-12-01"], "hard"),
                      feedback_row(user_id, rated["2026-12-03"], "hard"),
                      feedback_row(user_id, rated["2026-12-05"], "easy"),
                      feedback_row(user_id, rated["2026-12-06"], "easy")])
    plan = read_current_plan(database, user_id)
    last_day = last_plan_day(database, plan)

    def due():
        return ease_offer_due(database, user_id, plan, MONDAY_WEEK_2, last_day)

    def rate(day, felt):
        database.execute("UPDATE feedback SET felt = ? WHERE workout_id = ?", (felt, rated[day]))

    assert due() is False  # the newest 3 hold 1 hard (Wednesday's)
    rate("2026-12-05", "hard")
    assert due() is True  # 2 of the last 3

    dismiss_ease_offer(database, user_id, datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc))
    dismiss_ease_offer(database, user_id, datetime(2026, 12, 6, 23, 5, tzinfo=timezone.utc))  # safe to repeat
    assert due() is False
    rate("2026-12-06", "hard")
    assert due() is False  # 1 more hard rating since the dismissal isn't enough
    database.batch([feedback_row(user_id, rated["2026-12-07"], "hard")])
    assert due() is True  # 2 more: it's back
