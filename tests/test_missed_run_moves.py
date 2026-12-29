"""Today's missed or skipped plan run on a night the coach isn't asked (`backend/missed_run_moves.py`).

Seam: `handle_missed_run(database, user_id, today, comparison, skipped, recovery, cycle, now)`. The whole night, the
skip branches are covered through `run_nightly` (tests/test_nightly.py); these cases are the ones it doesn't reach:
the shift of the week back a day up to the next rest day, and when it's held back. Turso is the only boundary faked (`backend_db`).
"""

from datetime import date, datetime, time, timedelta

import pytest

from backend.coros_client import MELBOURNE
from backend.plan_pause import NIGHTLY_CHECK_HOUR
from backend.workout_comparison import DayComparison, WorkoutOutcome
from tests.support.core_rows import seed_user_with_plan, strength_workout_row, workout_row
from tests.support.fake_coros_api import EASY_30, EASY_45, INTERVALS_30, timed_run, unplanned_run
from tests.support.fake_speediance_cli import SPEEDIANCE_CREDS, FakeSpeedianceCli, install_fake_tool
from tests.support.health_summaries import CALM_RECOVERY, LUTEAL_CYCLE, POOR_RECOVERY

# The plan starts Mon 16 Nov, so Mon 23 Nov begins plan week 2 (to Sun 29 Nov).
MONDAY = date(2026, 11, 23)


def _missed_tonight(database, today, ad_hoc=False, run=INTERVALS_30):
    """Her missed `run` `today` (the plan's, or one she added; intervals by default) and an easy run on Thursday:
    (user_id, plan_id, the night's comparison)."""
    user_id, plan_id = seed_user_with_plan(
        database, dict(run, day=today.isoformat(), workout_id="today", status="missed",
                       **({"plan_id": None} if ad_hoc else {})),
        dict(EASY_30, day="2026-11-26"))
    outcome = WorkoutOutcome("today", run["title"], "missed", None, 30, None, None, ad_hoc=ad_hoc)
    return user_id, plan_id, DayComparison([outcome], [])


def _moved_copy_days(database):
    """The days the night's moved copies (rows with an adjustment) landed on."""
    return [row["scheduled_date"] for row in database.execute(
        "SELECT scheduled_date FROM workouts WHERE adjustment_id IS NOT NULL ORDER BY scheduled_date")]


def _ten_pm(day):
    return datetime.combine(day, time(NIGHTLY_CHECK_HOUR), tzinfo=MELBOURNE)


def _strength_day_tuesday(focus="upper_core", title="Upper body and core"):
    def save(database, user_id, plan_id):
        database.batch([strength_workout_row(user_id, plan_id, day="2026-11-24", focus=focus, title=title)])
    return save


def _a_run_on_sunday(database, user_id, plan_id):
    database.batch([workout_row(user_id, plan_id, day="2026-11-29", planned_duration_seconds=1800,
                                session_type="easy_run")])


LONG_EASY_RUN = dict(EASY_45, session_type="long_easy_run")
CASES = {
    # (today, today's missed run, extra rows, cycle summary, expected action, the days the night's copies land on)
    "a_strength_day_tomorrow_slides_a_day_with_it": (
        MONDAY, INTERVALS_30, _strength_day_tuesday(), None, "moved", ["2026-11-24", "2026-11-25"]),
    # Wed and Fri are free, but the shift is the only move: a leg day landing next to Thursday's run lets it go.
    "a_leg_day_landing_next_to_a_run_lets_even_a_key_run_go": (
        MONDAY, INTERVALS_30, _strength_day_tuesday("legs", "Legs and glutes"), None, "no_day", []),
    "a_hard_run_never_lands_in_her_cycles_easy_days": (MONDAY, INTERVALS_30, None, LUTEAL_CYCLE, "no_day", []),
    "a_long_easy_run_still_shifts_in_her_cycles_easy_days": (  # her cycle eases hard sessions only
        MONDAY, LONG_EASY_RUN, None, LUTEAL_CYCLE, "moved", ["2026-11-24"]),
    "no_rest_day_left_before_the_weeks_end": (date(2026, 11, 28), INTERVALS_30, _a_run_on_sunday, None, "no_day", []),
    "missed_on_the_plan_weeks_last_day_has_no_day_left": (date(2026, 11, 29), INTERVALS_30, None, None, "no_day", []),
}


@pytest.mark.parametrize("today, run, extra_rows, cycle, action, copy_days", CASES.values(), ids=CASES)
def test_a_missed_run_shifts_only_when_the_shifted_week_keeps_its_rules_and_easy_days(
    backend_db, today, run, extra_rows, cycle, action, copy_days
):
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    user_id, plan_id, comparison = _missed_tonight(database, today, run=run)
    if extra_rows:
        extra_rows(database, user_id, plan_id)
    now = _ten_pm(today)

    outcome = handle_missed_run(database, user_id, today, comparison, [], CALM_RECOVERY, cycle, now)

    assert outcome.action == action, backend_name
    assert _moved_copy_days(database) == copy_days


def test_a_missed_run_she_added_is_never_made_up(backend_db):
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    user_id, _, comparison = _missed_tonight(database, MONDAY, ad_hoc=True)

    outcome = handle_missed_run(database, user_id, MONDAY, comparison, [], CALM_RECOVERY, None, _ten_pm(MONDAY))

    assert outcome.action == "none", backend_name
    assert _moved_copy_days(database) == []


def test_a_missed_run_on_a_day_she_ran_outside_the_plan_is_let_go_never_moved_to_be_run_twice(backend_db):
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
    database.batch([workout_row(user_id, None, day="2026-11-24", title="Added run", planned_duration_seconds=1200)])


def _todays_run_saved_done(database, user_id, plan_id):  # e.g. a second night saving a late upload
    database.execute("UPDATE workouts SET status = 'completed' WHERE id = 'today'")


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
    # (today's run, other rows as (day, kwargs), recovery, today, expected action, day it moves to)
    # A too-busy skip of an easy run is made up like a miss.
    "too_busy_skip_of_an_easy_run_shifts_like_a_miss": (
        dict(EASY_30, status="skipped", skip_reason="too-busy"), [LONG_RUN_THU], CALM_RECOVERY, MONDAY,
        "moved", "2026-11-24"),
    # The hold-back window: a no-reason skip 6 days before holds today's run back; an injury skip 7 days before,
    # a too-busy skip, or an injury skip of a run she added don't.
    "a_no_reason_skip_six_days_before_holds_it_back": (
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
    # Her own entries never move: a day she skipped ahead, or a run or walk she added, stops the shift; a run she
    # added and then skipped frees its day.
    "a_day_she_skipped_ahead_tomorrow_stops_the_shift": (
        dict(INTERVALS_30, status="missed"),
        [LONG_RUN_THU, ("2026-11-24", dict(EASY_30, status="skipped", skip_reason="injury"))],
        CALM_RECOVERY, MONDAY, "no_day", None),
    "her_added_run_tomorrow_stops_the_shift": (
        dict(INTERVALS_30, status="missed"),
        [LONG_RUN_THU, ("2026-11-24", dict(EASY_30, title="Added run", plan_id=None))],
        CALM_RECOVERY, MONDAY, "no_day", None),
    "her_added_walk_tomorrow_stops_the_shift": (
        dict(INTERVALS_30, status="missed"),
        [LONG_RUN_THU, ("2026-11-24", dict(EASY_30, title="Added walk", plan_id=None, type="walk"))],
        CALM_RECOVERY, MONDAY, "no_day", None),
    "her_added_run_skipped_tomorrow_frees_its_day": (
        dict(INTERVALS_30, status="missed"),
        [LONG_RUN_THU, ("2026-11-24", dict(EASY_30, title="Added run", plan_id=None, status="skipped",
                                           skip_reason="too-busy"))],
        CALM_RECOVERY, MONDAY, "moved", "2026-11-24"),
    # Poor recovery: a hard run never lands in its easy days; an easy run still shifts into them.
    "poor_recovery_late_in_the_week_lets_a_hard_run_go": (
        dict(INTERVALS_30, status="missed"), [LONG_RUN_MON], POOR_RECOVERY, date(2026, 11, 26), "no_day", None),
    "poor_recovery_still_shifts_an_easy_run": (
        dict(EASY_30, status="missed"), [LONG_RUN_MON], POOR_RECOVERY, date(2026, 11, 26), "moved", "2026-11-27"),
    # Recovery that isn't poor keeps tomorrow: only a poor summary holds days back.
    "recovery_that_isnt_poor_keeps_tomorrow": (dict(INTERVALS_30, status="missed"), [LONG_RUN_MON], CALM_RECOVERY,
                                               date(2026, 11, 26),
                                               "moved", "2026-11-27"),
}


@pytest.mark.parametrize("today_run, others, recovery, today, action, to_date", HOLD_BACK_CASES.values(),
                         ids=HOLD_BACK_CASES)
def test_a_shift_is_held_back_by_recent_skips_her_own_entries_and_poor_recovery(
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


def test_a_moved_run_missed_again_moves_again_within_its_week_until_none_is_left(backend_db):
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
], ids=["wednesday_start_holds_its_share"])
def test_a_missed_run_in_a_short_week_1_is_held_to_its_share_of_run_days(backend_db, start_date, first_day, action,
                                                                              to_date):
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    friday = date(2026, 11, 20)
    user_id, _ = seed_user_with_plan(
        database, dict(EASY_30, day="2026-11-18", status="completed"),
        dict(EASY_30, day="2026-11-19", status="completed", title="Added run", plan_id=None),
        dict(INTERVALS_30, day=friday.isoformat(), workout_id="today", status="missed"),
        dict(LONG_RUN, day="2026-11-22"), start_date=start_date, first_day=first_day)
    comparison = DayComparison([WorkoutOutcome("today", "Intervals", "missed", None, 30, None, None)], [])

    outcome = handle_missed_run(database, user_id, friday, comparison, [], CALM_RECOVERY, None, _ten_pm(friday))

    assert (outcome.action, outcome.to_date and outcome.to_date.isoformat()) == (action, to_date), backend_name
    assert _moved_copy_days(database) == ([to_date] if to_date else [])


# The card's week (plan week 2, Mon 23 to Sun 29 Nov): on Tue the session she missed or skipped too busy, then
# planned sessions up to the first rest day, runs after it, and plan week 3's first run on Tue 1 Dec.
GM2_UPPER = '{"name": "Cadence · Upper body and core", "exercises": []}'
STRENGTH = "strength"
SHIFT_CASES = {
    # (the week as (day, run columns or STRENGTH), today's status, sessions shifted, live sessions after,
    #  rows that never change as id → day)
    # Tue Run 1 missed; Wed Strength, Thu Run 2, Fri rest, Sat Run 3: Wed and Thu move a day, Fri's rest is used.
    "a_missed_easy_run_shifts_the_week_to_the_next_rest_day": (
        [("2026-11-24", dict(timed_run("Run 1", "easy_run", 30), workout_id="tue", status="missed")),
         ("2026-11-25", STRENGTH),
         ("2026-11-26", dict(timed_run("Run 2", "easy_run", 30), workout_id="thu")),
         ("2026-11-28", dict(timed_run("Run 3", "easy_run", 30), workout_id="sat"))],
        "missed", 2,
        [("2026-11-24", "Run 1", "missed"), ("2026-11-25", "Run 1", "planned"),
         ("2026-11-26", "Upper body and core", "planned"), ("2026-11-27", "Run 2", "planned"),
         ("2026-11-28", "Run 3", "planned"), ("2026-12-01", "Run 4", "planned")],
        {"next-week": "2026-12-01", "sat": "2026-11-28"}),
    # Tue Strength skipped too busy; Wed Run 1, Thu rest, Sat Run 2, Sun Run 3: only Wed moves, Thu's rest is used.
    "a_too_busy_strength_skip_shifts_the_week_and_keeps_its_gm2_workout": (
        [("2026-11-24", STRENGTH),
         ("2026-11-25", dict(timed_run("Run 1", "easy_run", 30), workout_id="wed")),
         ("2026-11-28", dict(timed_run("Run 2", "easy_run", 30), workout_id="sat")),
         ("2026-11-29", dict(timed_run("Run 3", "easy_run", 30), workout_id="sun"))],
        "skipped", 1,
        [("2026-11-24", "Upper body and core", "skipped"), ("2026-11-25", "Upper body and core", "planned"),
         ("2026-11-26", "Run 1", "planned"), ("2026-11-28", "Run 2", "planned"),
         ("2026-11-29", "Run 3", "planned"), ("2026-12-01", "Run 4", "planned")],
        {"next-week": "2026-12-01", "sat": "2026-11-28", "sun": "2026-11-29"}),
}


@pytest.mark.parametrize("week, status, shifted, after, untouched", SHIFT_CASES.values(), ids=SHIFT_CASES)
def test_a_missed_or_too_busy_session_shifts_the_sessions_up_to_the_next_rest_day_back_a_day(
    backend_db, monkeypatch, tmp_path, week, status, shifted, after, untouched
):
    from backend.missed_run_moves import handle_missed_run
    from backend.planned_workouts import read_plan_workouts, week_level
    from backend.strength_pushes import push_strength_workouts

    database, backend_name, _, _ = backend_db
    tuesday = date(2026, 11, 24)
    runs = [dict(columns, day=day) for day, columns in week if columns != STRENGTH]
    runs.append(dict(timed_run("Run 4", "easy_run", 30), day="2026-12-01", workout_id="next-week"))
    user_id, plan_id = seed_user_with_plan(database, *runs, strength_days_per_week=1, target_date="2027-01-10")
    [strength_day] = [day for day, columns in week if columns == STRENGTH]
    skipped_today = status == "skipped"  # today's strength day, skipped as too busy in the app
    database.batch([strength_workout_row(user_id, plan_id, day=strength_day, focus="upper_core",
                                         title="Upper body and core", steps_json=GM2_UPPER,
                                         status="skipped" if skipped_today else "planned", strength_id="gym")])
    if skipped_today:
        database.execute("UPDATE workouts SET skip_reason = 'too-busy' WHERE id = 'gym'")
    # The night's comparison and skipped rows list runs only: a strength skip is read by the rule itself.
    outcomes = [] if skipped_today else [WorkoutOutcome("tue", "Run 1", "missed", None, 30, None, None)]

    def level():
        return week_level(read_plan_workouts(database, user_id, plan_id, "2026-11-23", "2026-11-29",
                                             with_moved_copy=True))
    level_before = level()

    outcome = handle_missed_run(database, user_id, tuesday, DayComparison(outcomes, []), [], CALM_RECOVERY, None,
                                _ten_pm(tuesday))

    assert (outcome.action, outcome.status, outcome.to_date, getattr(outcome, "shifted", None)) == (
        "moved", status, date(2026, 11, 25), shifted), backend_name
    live = database.execute(
        "SELECT scheduled_date, title, status, type, steps_json FROM workouts"
        " WHERE user_id = ? AND status != 'replaced' ORDER BY scheduled_date", (user_id,))
    assert [(row["scheduled_date"], row["title"], row["status"]) for row in live] == after
    # The strength day slides with its GM2 workout, so tonight's push sends it on its new day.
    assert {row["steps_json"] for row in live if row["type"] == "strength"} == {GM2_UPPER}
    # Everything after the used rest day, next week and the goal date stay as they were: the same rows, unchanged.
    kept = database.execute(f"SELECT id, scheduled_date FROM workouts WHERE status = 'planned'"
                            f" AND id IN ({', '.join('?' for _ in untouched)})", tuple(untouched))
    assert {row["id"]: row["scheduled_date"] for row in kept} == untouched
    assert database.execute("SELECT target_date FROM plans WHERE id = ?", (plan_id,)) == [
        {"target_date": "2027-01-10"}]
    # Each run counts once in the week's level: the moved session as a moved copy, the slid ones as themselves.
    assert level() == level_before
    # The GM2 gets the strength day once, the night before its new day.
    [new_day] = [row["scheduled_date"] for row in live if row["type"] == "strength" and row["status"] == "planned"]
    install_fake_tool(monkeypatch, tmp_path)
    cli = FakeSpeedianceCli(stdout="null", read_cwd=True)
    night_before = date.fromisoformat(new_day) - timedelta(days=1)
    for _ in range(2):  # a rerun sends nothing more
        lines = push_strength_workouts(database, SPEEDIANCE_CREDS, user_id, night_before, run=cli)
    assert len(cli.calls) == 1
    assert lines == [f"strength: already sent Cadence · {new_day} · Upper-Core"]


@pytest.mark.parametrize("status, reason, action", [
    ("skipped", "not-up-to-it", "let_go"),
    ("planned", None, "none"),  # passed without Mark done: it may have been done
], ids=["skipped_not_up_to_it", "passed_without_mark_done"])
def test_a_strength_day_skipped_for_another_reason_or_just_passed_shifts_nothing(backend_db, status, reason, action):
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    tuesday = date(2026, 11, 24)
    user_id, plan_id = seed_user_with_plan(database, dict(EASY_30, day="2026-11-25"), strength_days_per_week=1)
    database.batch([strength_workout_row(user_id, plan_id, day=tuesday.isoformat(), focus="upper_core",
                                         title="Upper body and core", status=status, strength_id="gym")])
    database.execute("UPDATE workouts SET skip_reason = ? WHERE id = 'gym'", (reason,))

    outcome = handle_missed_run(database, user_id, tuesday, DayComparison([], []), [], CALM_RECOVERY, None,
                                _ten_pm(tuesday))

    assert outcome.action == action, backend_name
    assert _moved_copy_days(database) == []


def test_a_practice_night_says_where_the_shift_would_go_and_saves_nothing(backend_db):
    # [A1] A practice run at 22:00 hasn't saved today's run missed: it still reads planned. The rule says the shift it
    # would make (today's run to tomorrow, tomorrow's a day later onto Thursday's rest day) and writes nothing.
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    tuesday = date(2026, 11, 24)
    user_id, _ = seed_user_with_plan(
        database, dict(timed_run("Run 1", "easy_run", 30), day="2026-11-24", workout_id="tue"),
        dict(timed_run("Run 2", "easy_run", 30), day="2026-11-25", workout_id="wed"),
        dict(timed_run("Run 3", "easy_run", 30), day="2026-11-28", workout_id="sat"))
    comparison = DayComparison([WorkoutOutcome("tue", "Run 1", "missed", None, 30, None, None)], [])
    before = database.execute("SELECT id, scheduled_date, status FROM workouts ORDER BY id")

    outcome = handle_missed_run(database, user_id, tuesday, comparison, [], CALM_RECOVERY, None, _ten_pm(tuesday),
                                dry_run=True)

    assert (outcome.action, outcome.to_date, outcome.shifted) == ("moved", date(2026, 11, 25), 1), backend_name
    assert database.execute("SELECT id, scheduled_date, status FROM workouts ORDER BY id") == before
    assert database.execute("SELECT id FROM adjustments") == []


@pytest.mark.parametrize("focus, title, action, live_strength_day", [
    ("legs", "Legs and glutes", "no_day", None),  # Wednesday's leg day would sit next to Thursday's run
    ("upper_core", "Upper body and core", "moved", "2026-11-25"),  # only a leg day can't be next to a run
], ids=["leg_day_next_to_a_run_is_let_go", "upper_core_day_next_to_a_run_shifts"])
def test_a_too_busy_strength_skip_moved_onto_tomorrow_keeps_the_leg_day_rules(backend_db, focus, title, action,
                                                                              live_strength_day):
    # [A2] Tue's strength day skipped as too busy; Wed is a rest day and Thu holds a run. Moving the strength day to
    # Wed puts it next to Thursday's run: fine for upper body and core, a broken week rule for a leg day.
    from backend.missed_run_moves import handle_missed_run

    database, backend_name, _, _ = backend_db
    tuesday = date(2026, 11, 24)
    user_id, plan_id = seed_user_with_plan(database, dict(EASY_30, day="2026-11-26"), strength_days_per_week=1)
    database.batch([strength_workout_row(user_id, plan_id, day=tuesday.isoformat(), focus=focus, title=title,
                                         status="skipped", strength_id="gym"),
                    ("UPDATE workouts SET skip_reason = 'too-busy' WHERE id = 'gym'", ())])

    outcome = handle_missed_run(database, user_id, tuesday, DayComparison([], []), [], CALM_RECOVERY, None,
                                _ten_pm(tuesday))

    assert outcome.action == action, backend_name
    planned = database.execute("SELECT scheduled_date FROM workouts WHERE type = 'strength' AND status = 'planned'")
    assert [row["scheduled_date"] for row in planned] == ([live_strength_day] if live_strength_day else [])


def _her_added_walk_on_the_rest_day(database, user_id, plan_id):
    database.batch([workout_row(user_id, None, day="2026-11-25", title="Added walk", type="walk",
                                planned_duration_seconds=1800)])


def _tomorrows_run_skipped_in_the_app(database, user_id, plan_id):
    database.execute("UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE id = 'tue'")


@pytest.mark.parametrize("meanwhile, tuesday_status", [
    (_her_added_walk_on_the_rest_day, "planned"),
    (_tomorrows_run_skipped_in_the_app, "skipped"),
], ids=["her added walk on the rest day", "tomorrow's run skipped"])
def test_her_edit_to_the_shifted_days_just_before_the_save_wins_and_nothing_is_saved(backend_db, monkeypatch,
                                                                                    meanwhile, tuesday_status):
    # [A3] Mon's run is missed; Tue's run would slide onto Wednesday's rest day. Just before the batch she adds a walk
    # on Wednesday, or skips Tuesday's run: the shift rolls back whole and her edit stays.
    from backend import missed_run_moves

    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(
        database, dict(INTERVALS_30, day=MONDAY.isoformat(), workout_id="today", status="missed"),
        dict(EASY_30, day="2026-11-24", workout_id="tue"), dict(EASY_30, day="2026-11-27"))
    comparison = DayComparison([WorkoutOutcome("today", "Intervals", "missed", None, 30, None, None)], [])
    real_save = missed_run_moves.save_app_change

    def change_first(*args, **kwargs):
        meanwhile(database, user_id, plan_id)
        return real_save(*args, **kwargs)

    monkeypatch.setattr(missed_run_moves, "save_app_change", change_first)

    outcome = missed_run_moves.handle_missed_run(database, user_id, MONDAY, comparison, [], CALM_RECOVERY, None,
                                                 _ten_pm(MONDAY))

    assert outcome.action == "changed_meanwhile", backend_name
    assert database.execute("SELECT id FROM adjustments") == []
    assert _moved_copy_days(database) == []
    assert database.execute("SELECT status, scheduled_date FROM workouts WHERE id = 'tue'") == [
        {"status": tuesday_status, "scheduled_date": "2026-11-24"}]
