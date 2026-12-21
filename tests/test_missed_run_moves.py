"""Today's missed or skipped plan run on a night the coach isn't asked (`backend/missed_run_moves.py`).

Seam: `handle_missed_run(database, user_id, today, comparison, skipped, recovery, cycle, now)`. The whole night, the
skip branches and the key-vs-easy rule are covered through `run_nightly` (tests/test_nightly.py); these cases are
the ones it doesn't reach. Turso is the only boundary faked (`backend_db` runs both back ends).
"""

from datetime import date, datetime, time

import pytest

from backend.coros_client import MELBOURNE
from backend.plan_pause import NIGHTLY_CHECK_HOUR
from backend.workout_comparison import DayComparison, WorkoutOutcome
from tests.support.core_rows import seed_user_with_plan, strength_workout_row, workout_row
from tests.support.fake_coros_api import EASY_30, EASY_45, INTERVALS_30, unplanned_run
from tests.support.health_summaries import CALM_RECOVERY, LUTEAL_CYCLE, POOR_RECOVERY

# The plan starts Mon 16 Nov, so Mon 23 Nov begins plan week 2 (to Sun 29 Nov).
MONDAY = date(2026, 11, 23)


def _missed_tonight(database, today, ad_hoc=False):
    """Her missed intervals run `today` (the plan's, or one she added) and an easy run on Thursday: (user_id, plan_id,
    the night's comparison)."""
    user_id, plan_id = seed_user_with_plan(
        database, dict(INTERVALS_30, day=today.isoformat(), workout_id="today", status="missed",
                       **({"plan_id": None} if ad_hoc else {})),
        dict(EASY_30, day="2026-11-26"))
    outcome = WorkoutOutcome("today", "Intervals", "missed", None, 30, None, None, ad_hoc=ad_hoc)
    return user_id, plan_id, DayComparison([outcome], [])


def _moved_copy_days(database):
    """The days the night's moved copies (rows with an adjustment) landed on."""
    return [row["scheduled_date"] for row in database.execute(
        "SELECT scheduled_date FROM workouts WHERE adjustment_id IS NOT NULL ORDER BY scheduled_date")]


def _ten_pm(day):
    return datetime.combine(day, time(NIGHTLY_CHECK_HOUR), tzinfo=MELBOURNE)


def _strength_day_tuesday(database, user_id, plan_id):
    database.batch([strength_workout_row(user_id, plan_id, day="2026-11-24", focus="upper_core",
                                         title="Upper body and core")])


CASES = {
    # (today, extra rows, cycle summary, expected action, day it moves to)
    "a_strength_day_tomorrow_is_passed_over": (MONDAY, _strength_day_tuesday, None, "moved", "2026-11-25"),
    "her_cycle_easy_window_keeps_its_days_free": (MONDAY, None, LUTEAL_CYCLE,
                                                  "moved", "2026-11-27"),
    "missed_on_the_plan_weeks_last_day_has_no_day_left": (date(2026, 11, 29), None, None, "no_day", None),
}


@pytest.mark.parametrize("today, extra_rows, cycle, action, to_date", CASES.values(), ids=CASES)
def test_a_missed_key_run_moves_only_to_a_free_allowed_day_later_in_its_plan_week(
    backend_db, today, extra_rows, cycle, action, to_date
):
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    user_id, plan_id, comparison = _missed_tonight(database, today)
    if extra_rows:
        extra_rows(database, user_id, plan_id)
    now = _ten_pm(today)

    outcome = handle_missed_run(database, user_id, today, comparison, [], CALM_RECOVERY, cycle, now)

    assert (outcome.action, outcome.to_date and outcome.to_date.isoformat()) == (action, to_date), backend_name
    assert _moved_copy_days(database) == ([to_date] if to_date else [])


def test_a_missed_run_she_added_is_never_made_up(backend_db):
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    user_id, _, comparison = _missed_tonight(database, MONDAY, ad_hoc=True)

    outcome = handle_missed_run(database, user_id, MONDAY, comparison, [], CALM_RECOVERY, None, _ten_pm(MONDAY))

    assert outcome.action == "none", backend_name
    assert _moved_copy_days(database) == []


def test_a_missed_key_run_on_a_day_she_ran_outside_the_plan_is_let_go_never_moved_to_be_run_twice(backend_db):
    # She ran today's intervals without starting the watch entry: it reads missed beside an unplanned run.
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    user_id, _, comparison = _missed_tonight(database, MONDAY)
    comparison.extras.append(unplanned_run(30))

    outcome = handle_missed_run(database, user_id, MONDAY, comparison, [], CALM_RECOVERY, None, _ten_pm(MONDAY))

    assert outcome.action == "let_go", backend_name
    assert _moved_copy_days(database) == []
    assert database.execute("SELECT id FROM adjustments") == []


def _her_added_run_on_the_chosen_day(database, user_id, plan_id):
    database.batch([workout_row(user_id, None, day="2026-11-24", title="Added run", planned_duration_s=1200)])


def _todays_run_saved_done(database, user_id, plan_id):  # e.g. a second night saving a late upload
    database.execute("UPDATE workouts SET status = 'done' WHERE id = 'today'")


def _adjustment_saved(source, created_at, used_ai):
    """A `meanwhile` change: another adjustment from `source` saved at `created_at` (UTC ISO)."""
    def save(database, user_id, plan_id):
        from backend.planned_workouts import adjustment_insert

        database.batch([adjustment_insert("other", user_id, plan_id, source, "missed", "Changed.", used_ai,
                                          created_at)])
    return save


@pytest.mark.parametrize("meanwhile", [
    _her_added_run_on_the_chosen_day,
    _todays_run_saved_done,
    _adjustment_saved("nightly", "2026-11-23T11:01:00+00:00", False),  # two nights at once: only one saves
    _adjustment_saved("check_in", "2026-11-23T11:06:00+00:00", True),  # its restart runs may break the move
], ids=["her added run", "today's run saved done", "another nightly change", "a check-in"])
def test_a_change_saved_just_before_the_move_wins_and_nothing_is_saved(backend_db, monkeypatch, meanwhile):
    # The day was free and the night unadjusted when picked; a change lands before the batch: the move rolls back whole.
    from backend import missed_run_moves

    database, backend_name, _, _ = backend_db
    user_id, plan_id, comparison = _missed_tonight(database, MONDAY)
    real_save = missed_run_moves.save_app_change

    def change_first(*args, **kwargs):
        meanwhile(database, user_id, plan_id)
        return real_save(*args, **kwargs)

    monkeypatch.setattr(missed_run_moves, "save_app_change", change_first)
    now = datetime(2026, 11, 23, 22, 5, tzinfo=MELBOURNE)

    outcome = missed_run_moves.handle_missed_run(database, user_id, MONDAY, comparison, [], CALM_RECOVERY, None, now)

    assert outcome.action == "changed_meanwhile", backend_name
    assert database.execute("SELECT id FROM adjustments WHERE user_id = ? AND id != 'other'", (user_id,)) == []
    assert _moved_copy_days(database) == []



LONG_RUN = dict(EASY_45, session_type="long_easy_run")
LONG_RUN_THU, LONG_RUN_MON = ("2026-11-26", LONG_RUN), ("2026-11-23", LONG_RUN)  # Monday's for a Thursday night
HOLD_BACK_CASES = {
    # (today's run, other rows as (day, kwargs), the week's long run first, recovery, today, expected action, day it
    #  moves to)
    # A too-busy skip of an easy run that isn't the week's longest is let go, like a miss.
    "too_busy_skip_of_an_easy_run_is_let_go": (
        dict(EASY_30, status="skipped", skip_reason="too-busy"), [LONG_RUN_THU], CALM_RECOVERY, MONDAY, "let_go", None),
    # The hold-back window: a no-reason skip 6 days before holds a key run back; an injury skip 7 days before,
    # a too-busy skip, or an injury skip of a run she added don't.
    "a_no_reason_skip_six_days_before_holds_a_key_run_back": (
        dict(INTERVALS_30, status="missed"),
        [LONG_RUN_THU, ("2026-11-17", dict(EASY_30, status="skipped", skip_reason=None))],
        CALM_RECOVERY, MONDAY, "let_go", None),
    "an_injury_skip_seven_days_before_is_past_the_window": (
        dict(INTERVALS_30, status="missed"),
        [LONG_RUN_THU, ("2026-11-16", dict(EASY_30, status="skipped", skip_reason="injury"))],
        CALM_RECOVERY, MONDAY, "moved", "2026-11-24"),
    "a_recent_too_busy_skip_doesnt_hold_back": (
        dict(INTERVALS_30, status="missed"),
        [LONG_RUN_THU, ("2026-11-21", dict(EASY_30, status="skipped", skip_reason="too-busy"))],
        CALM_RECOVERY, MONDAY, "moved", "2026-11-24"),
    "an_injury_skip_of_a_run_she_added_doesnt_hold_back": (
        dict(INTERVALS_30, status="missed"),
        [LONG_RUN_THU, ("2026-11-21", dict(EASY_30, status="skipped", skip_reason="injury", plan_id=None))],
        CALM_RECOVERY, MONDAY, "moved", "2026-11-24"),
    # Taken days are passed over: a skipped plan run, a run she added, done or still planned.
    "a_skipped_day_tomorrow_is_passed_over": (
        dict(INTERVALS_30, status="missed"),
        [LONG_RUN_THU, ("2026-11-24", dict(EASY_30, status="skipped", skip_reason="injury"))],
        CALM_RECOVERY, MONDAY, "moved", "2026-11-25"),
    "her_added_run_tomorrow_is_passed_over": (
        dict(INTERVALS_30, status="missed"),
        [LONG_RUN_THU, ("2026-11-24", dict(EASY_30, title="Added run", plan_id=None))],
        CALM_RECOVERY, MONDAY, "moved", "2026-11-27"),  # Wed would make Tue-Wed-Thu three in a row; Thu is the long run
    # Poor recovery late in the week: its easy days reach the week's end, so there's no day left.
    "poor_recovery_late_in_the_week_leaves_no_day": (
        dict(INTERVALS_30, status="missed"), [LONG_RUN_MON], POOR_RECOVERY, date(2026, 11, 26), "no_day", None),
    # Poor recovery that isn't poor keeps tomorrow: only a poor summary holds days back.
    "recovery_that_isnt_poor_keeps_tomorrow": (dict(INTERVALS_30, status="missed"), [LONG_RUN_MON], CALM_RECOVERY,
                                               date(2026, 11, 26),
                                               "moved", "2026-11-27"),
}


@pytest.mark.parametrize("today_run, others, recovery, today, action, to_date", HOLD_BACK_CASES.values(),
                         ids=HOLD_BACK_CASES)
def test_a_key_run_is_held_back_by_recent_skips_taken_days_and_poor_recovery(
    backend_db, today_run, others, recovery, today, action, to_date
):
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    rows = [dict(today_run, day=today.isoformat(), workout_id="today")]
    rows += [dict(kwargs, day=day) for day, kwargs in others]
    user_id, plan_id = seed_user_with_plan(database, *rows)
    skipped = database.execute(
        "SELECT id, plan_id, skip_reason FROM workouts WHERE id = 'today' AND status = 'skipped'")
    outcomes = [] if skipped else [WorkoutOutcome("today", today_run["title"], "missed", None, 30, None, None)]
    now = _ten_pm(today)

    outcome = handle_missed_run(database, user_id, today, DayComparison(outcomes, []), skipped, recovery, None, now)

    assert (outcome.action, outcome.to_date and outcome.to_date.isoformat()) == (action, to_date), backend_name
    assert _moved_copy_days(database) == ([to_date] if to_date else [])


def test_a_rerun_after_a_move_says_tonight_is_already_adjusted_and_moves_nothing_twice(backend_db):
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    user_id, _, comparison = _missed_tonight(database, MONDAY)
    now = _ten_pm(MONDAY)

    first = handle_missed_run(database, user_id, MONDAY, comparison, [], CALM_RECOVERY, None, now)
    rerun = handle_missed_run(database, user_id, MONDAY, comparison, [], CALM_RECOVERY, None, now.replace(minute=30))

    assert (first.action, rerun.action) == ("moved", "already_adjusted"), backend_name
    assert _moved_copy_days(database) == ["2026-11-24"]


def test_a_moved_key_run_missed_again_moves_again_within_its_week_until_none_is_left(backend_db):
    # The next night the copy is missed too: the rule moves it again, never into next week, and each night's
    # original stays missed.
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database, dict(INTERVALS_30, day="2026-11-27", workout_id="fri",
                                                          status="missed"))
    day, workout_id, moves = date(2026, 11, 27), "fri", []
    for _ in range(3):
        now = _ten_pm(day)
        comparison = DayComparison([WorkoutOutcome(workout_id, "Intervals", "missed", None, 30, None, None)], [])
        outcome = handle_missed_run(database, user_id, day, comparison, [], CALM_RECOVERY, None, now)
        moves.append((outcome.action, outcome.to_date and outcome.to_date.isoformat()))
        if outcome.action != "moved":
            break
        [copy] = database.execute("SELECT id FROM workouts WHERE scheduled_date = ? AND status = 'planned'",
                                  (outcome.to_date.isoformat(),))
        database.execute("UPDATE workouts SET status = 'missed' WHERE id = ?", (copy["id"],))
        day, workout_id = outcome.to_date, copy["id"]

    assert moves == [("moved", "2026-11-28"), ("moved", "2026-11-29"), ("no_day", None)], backend_name
    statuses = database.execute("SELECT scheduled_date, status FROM workouts WHERE user_id = ? ORDER BY scheduled_date",
                                (user_id,))
    assert [(row["scheduled_date"], row["status"]) for row in statuses] == [
        ("2026-11-27", "missed"), ("2026-11-28", "missed"), ("2026-11-29", "missed")]


# The week of Mon 16 to Sun 22 Nov with Wed done, a done run she added Thu and a long run Sun: 3 run days. Friday's
# intervals are missed; Saturday is the only day left. A Wednesday start's short week 1 holds 3 of the plan's 4 run
# days (`first_week_split`), so a 4th is over its share; a Monday start's full week 1 takes it, and so does week 2
# of a plan that started on a Wednesday the week before (only week 1 is short).
@pytest.mark.parametrize("start_date, first_day, action, to_date", [
    ("2026-11-16", "2026-11-18", "no_day", None),
    ("2026-11-16", "2026-11-16", "moved", "2026-11-21"),
    ("2026-11-09", "2026-11-11", "moved", "2026-11-21"),  # [A1]
], ids=["wednesday_start_holds_its_share", "monday_start_takes_a_fourth_run", "week_2_of_a_wednesday_start_is_full"])
def test_a_missed_key_run_in_a_short_week_1_is_held_to_its_share_of_run_days(backend_db, start_date, first_day, action,
                                                                              to_date):
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    friday = date(2026, 11, 20)
    user_id, _ = seed_user_with_plan(
        database, dict(EASY_30, day="2026-11-18", status="done"),
        dict(EASY_30, day="2026-11-19", status="done", title="Added run", plan_id=None),
        dict(INTERVALS_30, day=friday.isoformat(), workout_id="today", status="missed"),
        dict(LONG_RUN, day="2026-11-22"), start_date=start_date, first_day=first_day)
    comparison = DayComparison([WorkoutOutcome("today", "Intervals", "missed", None, 30, None, None)], [])

    outcome = handle_missed_run(database, user_id, friday, comparison, [], CALM_RECOVERY, None, _ten_pm(friday))

    assert (outcome.action, outcome.to_date and outcome.to_date.isoformat()) == (action, to_date), backend_name
    assert _moved_copy_days(database) == ([to_date] if to_date else [])
