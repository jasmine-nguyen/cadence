"""The nightly check's plain-code plan changes (`backend/nightly_plan_changes.py`).

The whole night (the ease saved before the sync, the coach never asked) is covered through `run_nightly` in
tests/test_nightly.py; this file covers the save's all-or-nothing guard directly.
"""

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from backend.coros_client import MELBOURNE
from backend.ease_explanations import ease_explanation
from backend.nightly_plan_changes import apply_nightly_plan_changes
from backend.workout_comparison import DayComparison, WorkoutOutcome
from tests.support.core_rows import (
    feedback_row, save_adjustment, seed_user_with_plan, strength_push_rows, strength_workout_row,
)
from tests.support.health_summaries import LUTEAL_CYCLE, POOR_RECOVERY
from tests.support.fake_coros_api import (
    EASY_30, INTERVALS_30, melbourne_day, melbourne_today, timed_run, unplanned_run, walk_then_run_steps,
)


def test_a_check_in_saved_while_the_night_eased_wins_and_the_ease_saves_nothing(backend_db):
    # [A6] Poor recovery eases tomorrow's intervals, but a check-in's change lands after the night read the week
    # (`now`): her check-in wins, no row is replaced and no nightly adjustment is saved.
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database, dict(INTERVALS_30, day=melbourne_day(1), workout_id="intervals"),
                                           start_date=melbourne_day(-7))
    now = datetime.now(MELBOURNE)
    save_adjustment(database, user_id, plan_id, "check_in", now + timedelta(seconds=1))

    outcome = apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], []), [],
                                         POOR_RECOVERY, None, now, missed_run=False)

    assert outcome.changes is None, backend_name
    assert outcome.lines == ["run_nightly: the plan changed meanwhile (another change saved first); nothing saved"]
    [row] = database.execute("SELECT status, session_type FROM workouts WHERE id = 'intervals'")
    assert (row["status"], row["session_type"]) == ("planned", "intervals")
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []


def _skip_intervals_meanwhile(monkeypatch, database, where="id = 'intervals'"):
    """She skips tomorrow's intervals (or the planned run `where` picks) after the night read the week, just before
    its save."""
    from backend import nightly_plan_changes

    real = nightly_plan_changes.save_replaced_rows

    def skip_then_save(*args, **kwargs):
        database.execute("UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy'"
                         f" WHERE {where} AND status = 'planned'")
        return real(*args, **kwargs)

    monkeypatch.setattr(nightly_plan_changes, "save_replaced_rows", skip_then_save)


@pytest.mark.parametrize("meanwhile, line, status, nightly_saved", [
    # Her skip lands between the read and the save: the replace falls short, nothing is saved.
    ("her_skip", "run_nightly: the plan changed meanwhile (another change saved first); nothing saved",
     "skipped", 0),
    # Another nightly change already saved tonight (a rerun): nothing eased, no second adjustment.
    ("earlier_nightly_change", "run_nightly: already adjusted tonight, nothing eased", "planned", 1),
], ids=["her skip meanwhile", "already adjusted tonight"])
def test_the_ease_saves_once_a_night_and_never_over_her_edit(backend_db, monkeypatch, meanwhile, line, status,
                                                            nightly_saved):
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database, dict(INTERVALS_30, day=melbourne_day(1), workout_id="intervals"),
                                           start_date=melbourne_day(-7))
    now = datetime.now(MELBOURNE)
    if meanwhile == "her_skip":
        _skip_intervals_meanwhile(monkeypatch, database)
    else:
        save_adjustment(database, user_id, plan_id, "nightly", now)

    outcome = apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], []), [],
                                         POOR_RECOVERY, None, now, missed_run=False)

    assert (outcome.changes, outcome.lines) == (None, [line]), backend_name
    [row] = database.execute("SELECT status, session_type FROM workouts WHERE id = 'intervals'")
    assert (row["status"], row["session_type"]) == (status, "intervals")
    assert len(database.execute("SELECT id FROM adjustments WHERE source = 'nightly'")) == nightly_saved


MISSED_TODAY = DayComparison([WorkoutOutcome("today", "Intervals", "missed", None, 30, None, None)], [])


@pytest.mark.parametrize("hurts, action", [(False, "moved"), (True, "let go")])
def test_a_missed_run_moves_unless_something_hurts_even_with_nothing_to_ease(backend_db, hurts, action):
    database, backend_name, _, _ = backend_db
    night, now = date(2026, 11, 18), datetime(2026, 11, 18, 22, tzinfo=MELBOURNE)  # a Wednesday
    user_id, _ = seed_user_with_plan(
        database, dict(timed_run("Easy run", "easy_run", 30), day="2026-11-10", workout_id="rated", status="completed"),
        dict(INTERVALS_30, day=night.isoformat(), workout_id="today", status="missed"), start_date="2026-11-02")
    if hurts:
        database.batch([feedback_row(user_id, "rated", "easy", hurts_at="2026-11-18T00:00:00+00:00")])

    outcome = apply_nightly_plan_changes(database, user_id, night, MISSED_TODAY, [], None, None, now)

    assert len(outcome.lines) == 1 and action in outcome.lines[0], (backend_name, outcome.lines)


def test_a_too_busy_strength_skip_already_sent_to_the_gm2_shifts_and_names_the_sent_workout_for_removal(backend_db):
    # Tue 24 Nov: today's leg day went to the GM2 last night, then she skipped it as too busy. It moves to Wed (a
    # rest day), and the night's line says to remove the one sent for today; never the reason.
    database, backend_name, _, _ = backend_db
    night, now = date(2026, 11, 24), datetime(2026, 11, 24, 22, tzinfo=MELBOURNE)
    user_id, plan_id = seed_user_with_plan(database, dict(INTERVALS_30, day="2026-11-27"), strength_days_per_week=1)
    database.batch([strength_workout_row(user_id, plan_id, day=night.isoformat(), status="skipped", strength_id="gym",
                                         skip_reason="too-busy"),
                    *strength_push_rows(user_id, "gym", night.isoformat())])

    outcome = apply_nightly_plan_changes(database, user_id, night, DayComparison([], []), [], None, None, now)

    assert outcome.lines == [
        "run_nightly: skipped session moved 2026-11-24 → 2026-11-25, 0 after it a day later, no planner call;"
        " strength: Cadence · 2026-11-24 · Legs needs removing in the Speediance app"], backend_name


@pytest.mark.parametrize("reported_days_ago, eased", [
    (0, {2, 3}),  # said today: the same night eases the next 3 days
    (1, {2}),  # last night's check failed: tonight still eases the days left
    (3, set()),  # the days are over
])
def test_something_hurts_eases_hard_and_long_runs_and_lets_a_missed_key_run_go(backend_db, reported_days_ago, eased):
    # Fri 20 Nov 2026, 22:00 in Melbourne. The run she rated is from days ago: only the report's time counts.
    database, backend_name, _, _ = backend_db
    night = date(2026, 11, 20)
    now = datetime(2026, 11, 20, 22, tzinfo=MELBOURNE)

    def day(offset):
        return (night + timedelta(days=offset)).isoformat()

    user_id, plan_id = seed_user_with_plan(
        database, dict(timed_run("Easy run", "easy_run", 30), day=day(-9), workout_id="rated", status="completed"),
        dict(INTERVALS_30, day=day(0), workout_id="today", status="missed"),
        dict(INTERVALS_30, day=day(2), workout_id="hard"),
        dict(timed_run("Long run", "long_easy_run", 45), day=day(3), workout_id="long"),
        dict(INTERVALS_30, day=day(4), workout_id="later"), start_date="2026-11-02")
    said_at = (now - timedelta(days=reported_days_ago, hours=12)).astimezone(timezone.utc)
    database.batch([feedback_row(user_id, "rated", "easy", hurts_at=said_at.isoformat())])
    outcome = apply_nightly_plan_changes(database, user_id, night, MISSED_TODAY, [], None, None, now)

    planned = database.execute("SELECT scheduled_date, session_type, title, why_today FROM workouts"
                               " WHERE plan_id = ? AND status = 'planned'", (plan_id,))
    assert {row["scheduled_date"] for row in planned if row["session_type"] == "easy_run"} == {
        day(offset) for offset in eased}, backend_name
    assert outcome.eased_until == (night + timedelta(days=3 - reported_days_ago) if eased else None)
    if eased:
        # Not moved to the free day before the eased runs; nothing saved or printed says why.
        assert outcome.lines[-1] == "run_nightly: missed session let go, no planner call"
        assert day(1) not in {row["scheduled_date"] for row in planned}
        texts = [*outcome.lines, *(f"{row['title']} {row['why_today']}" for row in planned),
                 *(row["reason"] for row in database.execute("SELECT reason FROM adjustments"))]
        assert not any(word in text.lower() for text in texts for word in ("hurt", "pain", "injur"))


# A long break: the plan starts Mon 5 Oct, is paused 1 Nov and resumed on the night of Fri 20 Nov from 21 Nov, so
# the runs planned for 2 and 4 Nov move to 22 and 24 Nov; tonight (20 Nov) is before the first run back (22 Nov).
BREAK_START, BREAK_NIGHT = "2026-10-05", date(2026, 11, 20)


def _resumed_after_a_break(database, *before_pause):
    """Seed `before_pause` runs (day, minutes, session type, status), then 40-min intervals on 2 Nov and a 45-min
    long run on 4 Nov, pause on 1 Nov and resume on 20 Nov. Returns (user_id, plan_id)."""
    from backend.plan_pause import resume_plan

    runs = [dict(timed_run("Easy run", session_type, minutes), day=day, status=status)
            for day, minutes, session_type, status in before_pause]
    user_id, plan_id = seed_user_with_plan(
        database, *runs, dict(timed_run("Intervals", "intervals", 40), day="2026-11-02"),
        dict(timed_run("Long run", "long_easy_run", 45), day="2026-11-04"),
        start_date=BREAK_START, weeks_total=16, status="paused", paused_on="2026-11-01")
    resume_plan(database, user_id, BREAK_NIGHT, BREAK_NIGHT + timedelta(days=1))
    return user_id, plan_id


def _week_back(database, plan_id):
    """The first week back's planned runs: {date: (session_type, planned minutes)}."""
    return {row["scheduled_date"]: (row["session_type"], round(row["planned_duration_seconds"] / 60))
            for row in database.execute(
                "SELECT scheduled_date, session_type, planned_duration_seconds FROM workouts WHERE plan_id = ?"
                " AND status = 'planned' AND scheduled_date BETWEEN '2026-11-22' AND '2026-11-28'", (plan_id,))}


def test_a_break_ease_beaten_by_her_skip_isnt_marked_handled_so_the_next_night_eases_it(backend_db, monkeypatch):
    # [A1] She skips the 24 Nov long run after the night read the week: nothing is eased, and the resume isn't marked
    # handled, so the next night before the first run back still eases it (capped by week 3's 25-min longest run).
    database, backend_name, _, _ = backend_db
    from backend.plan_pause import read_return_from_break

    user_id, plan_id = _resumed_after_a_break(database, ("2026-10-21", 25, "easy_run", "completed"),
                                              ("2026-10-28", 30, "easy_run", "completed"))
    _skip_intervals_meanwhile(monkeypatch, database, "scheduled_date = '2026-11-24'")
    now = datetime.now(MELBOURNE)

    outcome = apply_nightly_plan_changes(database, user_id, BREAK_NIGHT, DayComparison([], []), [], None, None, now,
                                         missed_run=False)

    assert outcome.changes is None, backend_name
    assert not any("long break" in line for line in outcome.lines)  # nothing eased, so no "eased" line
    assert _week_back(database, plan_id) == {"2026-11-22": ("intervals", 40)}
    next_night = BREAK_NIGHT + timedelta(days=1)
    assert read_return_from_break(database, user_id, next_night) is not None
    outcome = apply_nightly_plan_changes(database, user_id, next_night, DayComparison([], []), [], None, None,
                                         now + timedelta(days=1, minutes=1), missed_run=False)

    assert outcome.changes == 1
    assert "run_nightly: back after a long break, the first week back eased" in outcome.lines
    assert _week_back(database, plan_id) == {"2026-11-22": ("easy_run", 25)}
    assert read_return_from_break(database, user_id, next_night) is None


def test_a_practice_run_on_a_break_night_says_it_would_ease_and_saves_and_marks_nothing(backend_db):
    # [A9] A practice run prints "would ease", never the "eased" line, saves nothing and leaves the resume unhandled.
    database, backend_name, _, _ = backend_db
    from backend.plan_pause import read_return_from_break

    user_id, plan_id = _resumed_after_a_break(database, ("2026-10-21", 25, "easy_run", "completed"),
                                              ("2026-10-28", 30, "easy_run", "completed"))

    outcome = apply_nightly_plan_changes(database, user_id, BREAK_NIGHT, DayComparison([], []), [], None, None,
                                         datetime.now(MELBOURNE), dry_run=True, missed_run=False)

    assert "run_nightly: back after a long break, would ease the first week back" in outcome.lines, backend_name
    assert not any("first week back eased" in line for line in outcome.lines)
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []
    assert _week_back(database, plan_id) == {"2026-11-22": ("intervals", 40), "2026-11-24": ("long_easy_run", 45)}
    assert read_return_from_break(database, user_id, BREAK_NIGHT) is not None


def test_a_week_back_already_within_the_cap_saves_nothing_and_is_marked_handled(backend_db):
    # [A2] Week 3 (the week before the break) had a 50-min longest run, and she skipped the first run back's
    # intervals, so the week back holds only the 45-min long run: nothing to change, no adjustment, and the resume
    # is marked handled so later nights don't look again.
    database, backend_name, _, _ = backend_db
    from backend.plan_pause import read_return_from_break

    user_id, plan_id = _resumed_after_a_break(database, ("2026-10-21", 50, "long_easy_run", "completed"),
                                              ("2026-10-28", 30, "easy_run", "completed"))
    database.execute("UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE plan_id = ?"
                     " AND scheduled_date = '2026-11-22' AND status = 'planned'", (plan_id,))
    assert read_return_from_break(database, user_id, BREAK_NIGHT) is not None  # 24 Nov is now the first run back

    outcome = apply_nightly_plan_changes(database, user_id, BREAK_NIGHT, DayComparison([], []), [], None, None,
                                         datetime.now(MELBOURNE), missed_run=False)

    assert outcome.changes is None, backend_name
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []
    assert _week_back(database, plan_id) == {"2026-11-24": ("long_easy_run", 45)}
    assert read_return_from_break(database, user_id, BREAK_NIGHT) is None


def test_a_break_night_in_her_cycle_window_saves_one_fatigue_change_held_easy_to_the_week_backs_end(backend_db):
    # [A4] Her cycle's window and the break both ease tonight: kind `fatigue` (the cycle isn't the only reason), one
    # adjustment, and the coach is held easy to the week back's last day (28 Nov), the later window's end.
    database, backend_name, _, _ = backend_db

    user_id, plan_id = _resumed_after_a_break(database, ("2026-10-21", 25, "easy_run", "completed"),
                                              ("2026-10-28", 30, "easy_run", "completed"))

    outcome = apply_nightly_plan_changes(database, user_id, BREAK_NIGHT, DayComparison([], []), [], None,
                                         LUTEAL_CYCLE, datetime.now(MELBOURNE),
                                         missed_run=False)

    assert (outcome.changes, outcome.eased_until) == (2, date(2026, 11, 28)), backend_name
    assert [row["kind"] for row in database.execute(
        "SELECT kind FROM adjustments WHERE source = 'nightly' AND used_ai = 0")] == ["fatigue"]


@pytest.mark.parametrize("unplanned_min, held", [(10, False)], ids=["under the level"])
def test_an_unplanned_run_is_weighed_by_the_weeks_planned_running_minutes_never_its_walks(backend_db, unplanned_min,
                                                                                          held):
    # The plan week (from 2 days ago): a 20-min run missed, today's walk-then-run done as planned (28 min on the
    # watch, 8 of them running) and another to come: a level of 36 running minutes. Today's run counts its 8 planned
    # running minutes, never its 28 on the watch (28 + 8 + 10 = 46 would be over): 8 + 8 + 10 = 26 fits,
    # 8 + 8 + 21 = 37 doesn't.
    database, backend_name, _, _ = backend_db
    walk_run = dict(title="Walk-run", session_type="walk_run", planned_duration_seconds=28 * 60,
                    steps_json=json.dumps(walk_then_run_steps(20, 8)))
    user_id, plan_id = seed_user_with_plan(
        database, dict(timed_run("Easy run", "easy_run", 20), day=melbourne_day(-2), status="missed"),
        dict(walk_run, day=melbourne_day(0), status="completed", actual_duration_seconds=28 * 60),
        dict(walk_run, day=melbourne_day(2), workout_id="ahead"), start_date=melbourne_day(-9))
    unplanned = unplanned_run(unplanned_min)

    outcome = apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], [unplanned]), [],
                                         None, None, datetime.now(MELBOURNE), missed_run=False)

    saved = database.execute("SELECT kind, used_ai FROM adjustments WHERE source = 'nightly'")
    assert saved == ([{"kind": "fatigue", "used_ai": 0}] if held else []), backend_name
    assert outcome.changes == (1 if held else None)
    assert outcome.lines == ([
        "run_nightly: an unplanned run took the week over its level, held 1 run(s) to it"] if held else [])


def _week_with_an_unplanned_run(database):
    """The plan week from 2 days ago (the plan started 9 days ago): a 30-min run missed, today's 30 done, and two
    30-min runs still to come (+2 and +4 days): a level of 120 running minutes. Returns (user_id, plan_id)."""

    return seed_user_with_plan(
        database, dict(EASY_30, day=melbourne_day(-2), status="missed"),
        dict(EASY_30, day=melbourne_day(0), status="completed", actual_duration_seconds=1800),
        dict(EASY_30, day=melbourne_day(2), workout_id="later"), dict(EASY_30, day=melbourne_day(4), workout_id="last"),
        start_date=melbourne_day(-9))


@pytest.mark.parametrize("cycle, dry_run, verb", [
    (None, False, "held"),
    # Her cycle's window has nothing hard to ease: the hold is still a hold (kind fatigue), never a 'period' change.
    (LUTEAL_CYCLE, False, "held"),
    (None, True, "would hold"),
], ids=["a hold", "a hold in her cycle window", "a practice run"])
def test_a_night_that_holds_the_week_after_an_unplanned_run_says_so_and_saves_one_fatigue_change(
    backend_db, cycle, dry_run, verb
):
    # [A1] 30 done + 40 unplanned + 60 still to come = 130 > 120: the two runs ahead are held (2 runs changed).
    database, backend_name, _, _ = backend_db
    user_id, plan_id = _week_with_an_unplanned_run(database)
    unplanned = unplanned_run(40)
    now = datetime.now(MELBOURNE)

    outcome = apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], [unplanned]), [],
                                         None, cycle, now, dry_run=dry_run, missed_run=False)

    assert f"run_nightly: an unplanned run took the week over its level, {verb} 2 run(s) to it" in outcome.lines, (
        backend_name, outcome.lines)
    assert not any("easy runs" in line for line in outcome.lines)  # nothing was eased
    saved = database.execute("SELECT kind, used_ai FROM adjustments WHERE source = 'nightly'")
    assert saved == ([] if dry_run else [{"kind": "fatigue", "used_ai": 0}])
    if not dry_run:  # a rerun the same night saves nothing more
        apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], [unplanned]), [],
                                   None, cycle, now + timedelta(minutes=1), missed_run=False)
        assert len(database.execute("SELECT id FROM adjustments WHERE source = 'nightly'")) == 1


def test_a_skip_ease_without_an_unplanned_run_never_says_the_week_was_held(backend_db):
    # [A2] A not-up-to-it skip today eases tomorrow's intervals; no unplanned run, so no hold line.
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(
        database, dict(INTERVALS_30, day=melbourne_day(0), workout_id="skipped", status="skipped"),
        dict(INTERVALS_30, day=melbourne_day(1), workout_id="intervals"), start_date=melbourne_day(-7))
    skipped = [{"id": "skipped", "plan_id": plan_id, "skip_reason": "not-up-to-it"}]

    outcome = apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], []), skipped,
                                         None, None, datetime.now(MELBOURNE), missed_run=False)

    assert "run_nightly: eased 1 run(s) to easy runs" in outcome.lines, backend_name
    assert not any("unplanned" in line or "held" in line for line in outcome.lines), outcome.lines


def test_an_unplanned_run_past_the_whole_weeks_level_keeps_every_run_ahead_at_its_shortest(backend_db):
    # [A5] 30 done + 200 unplanned is far over 120: the hold can't fit, so each run ahead is cut to its shortest
    # whole running minute, never removed or moved, never to 0.
    from backend.planned_workouts import whole_minutes

    database, backend_name, _, _ = backend_db
    user_id, plan_id = _week_with_an_unplanned_run(database)
    unplanned = unplanned_run(200)
    # The later run was eased on an earlier night: held only tonight, its copy drops those old reasons.
    database.execute("UPDATE workouts SET ease_reasons = ? WHERE id = 'later'", (json.dumps(
        {"from": "intervals", "shortened_only": False, "reasons": [{"reason": "recovery", "until": melbourne_day(1)}]}),))

    outcome = apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], [unplanned]), [],
                                         None, None, datetime.now(MELBOURNE), missed_run=False)

    assert outcome.changes == 2, backend_name
    live = database.execute("SELECT scheduled_date, steps_json, planned_duration_seconds, ease_reasons FROM workouts"
                            " WHERE plan_id = ? AND status = 'planned' ORDER BY scheduled_date", (plan_id,))
    assert [row["scheduled_date"] for row in live] == [melbourne_day(2), melbourne_day(4)]
    assert all(0 < whole_minutes(row).running < 30 for row in live)
    assert [row["ease_reasons"] for row in live] == [None, None]


def test_a_night_that_eases_two_runs_for_different_reasons_saves_each_its_own(backend_db):
    # [A1] Wed 18 Nov 2026, 22:00: poor recovery and her cycle (expected Fri 20 Nov) to Sat 21 Nov. Thursday's
    # intervals are eased by both, her cycle first; Saturday's long run only by poor recovery (her cycle never eases a
    # long run); Friday's easy run isn't eased, so it has none. WHY TODAY stays neutral.
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(
        database, dict(INTERVALS_30, day="2026-11-19", workout_id="intervals"),
        dict(timed_run("Easy run", "easy_run", 30), day="2026-11-20", workout_id="easy"),
        dict(timed_run("Long run", "long_easy_run", 60), day="2026-11-21", workout_id="long"),
        start_date="2026-11-16")

    outcome = apply_nightly_plan_changes(database, user_id, date(2026, 11, 18), DayComparison([], []), [],
                                         POOR_RECOVERY, LUTEAL_CYCLE, datetime(2026, 11, 18, 22, tzinfo=MELBOURNE),
                                         missed_run=False)

    assert outcome.changes == 2, (backend_name, outcome.lines)
    rows = {row["scheduled_date"]: row for row in database.execute(
        "SELECT scheduled_date, session_type, why_today, ease_reasons FROM workouts"
        " WHERE plan_id = ? AND status = 'planned'", (plan_id,))}
    eased = rows["2026-11-19"]
    assert (eased["session_type"], eased["why_today"]) == ("easy_run", "Eased to an easy run tonight.")
    assert {day: ease_explanation(row["ease_reasons"], day) for day, row in rows.items()} == {
        "2026-11-19": "Your period is expected around 20 Nov, so hard runs are easy until 21 Nov."
                      " Your recovery has been low, so hard and long runs are easy until 21 Nov.",
        "2026-11-20": None,
        "2026-11-21": "Your recovery has been low, so hard and long runs are easy until 21 Nov.",
    }


def test_a_run_eased_and_held_the_same_night_keeps_its_reason_and_a_run_only_held_gets_none(backend_db):
    # [A2] Poor recovery eases the intervals in 2 days, and an unplanned 40 min run takes the week over its level, so
    # both runs ahead are held too: the eased one keeps its reason, the one only held has none and a neutral line.
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(
        database, dict(EASY_30, day=melbourne_day(-2), status="missed"),
        dict(EASY_30, day=melbourne_day(0), status="completed", actual_duration_seconds=1800),
        dict(INTERVALS_30, day=melbourne_day(2), workout_id="later"),
        dict(EASY_30, day=melbourne_day(4), workout_id="last"), start_date=melbourne_day(-9))

    outcome = apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], [unplanned_run(40)]),
                                         [], POOR_RECOVERY, None, datetime.now(MELBOURNE), missed_run=False)

    assert outcome.changes == 2, (backend_name, outcome.lines)
    rows = {row["scheduled_date"]: row for row in database.execute(
        "SELECT scheduled_date, why_today, ease_reasons FROM workouts WHERE plan_id = ? AND status = 'planned'",
        (plan_id,))}
    until = date.fromisoformat(melbourne_day(3)).strftime("%-d %b")
    assert ease_explanation(rows[melbourne_day(2)]["ease_reasons"], melbourne_day(2)) == (
        f"Your recovery has been low, so hard and long runs are easy until {until}.")
    assert (rows[melbourne_day(4)]["why_today"], rows[melbourne_day(4)]["ease_reasons"]) == ("Shortened tonight.", None)


# Wed 18 Nov 2026, 22:00 in Melbourne: each signal below keeps tomorrow to Sat 21 Nov (the next 3 days) easy.
LEG_NIGHT, LEG_NOW = date(2026, 11, 18), datetime(2026, 11, 18, 22, tzinfo=MELBOURNE)
LEG_DAY_SIGNALS = {
    "recovery": dict(recovery=POOR_RECOVERY),
    "cycle": dict(cycle=LUTEAL_CYCLE),
    "pain": dict(hurts_at=(LEG_NOW - timedelta(hours=12)).astimezone(timezone.utc).isoformat()),
    "skip": dict(skip_reason="injury"),
}


def _leg_days_in_an_easy_window(database, signal, upper_core):
    """Her plan from Mon 16 Nov with a done run she rated, a done upper/core day (Tue 17, workout "upper newer") when
    `upper_core`, and leg days: planned tomorrow ("swap"), sent to the GM2 on Fri 20 ("sent"), done on Sat 21 ("done",
    status only) and planned on Sun 22, the day after the easy days ("outside"). Returns (user_id, the night's
    apply_nightly_plan_changes keyword arguments for `signal`)."""
    def day(offset):
        return (LEG_NIGHT + timedelta(days=offset)).isoformat()

    user_id, plan_id = seed_user_with_plan(
        database, dict(timed_run("Easy run", "easy_run", 30), day=day(-9), workout_id="rated", status="completed"),
        strength_days_per_week=2)
    upper = [strength_workout_row(user_id, plan_id, day=day(-1), focus="upper_core", title="Upper body & core strength",
                                  steps_json="upper newer", status="completed")] if upper_core else []
    database.batch([
        *upper,
        strength_workout_row(user_id, plan_id, day=day(1), steps_json="legs planned", strength_id="swap",
                             strength_progress_json='{"set": "by last time"}'),
        strength_workout_row(user_id, plan_id, day=day(2), steps_json="legs planned", strength_id="sent"),
        *strength_push_rows(user_id, "sent", day(2)),
        strength_workout_row(user_id, plan_id, day=day(3), steps_json="legs planned", strength_id="done",
                             status="completed"),
        strength_workout_row(user_id, plan_id, day=day(4), steps_json="legs planned", strength_id="outside"),
    ])
    settings = LEG_DAY_SIGNALS[signal]
    if "hurts_at" in settings:
        database.batch([feedback_row(user_id, "rated", "easy", hurts_at=settings["hurts_at"])])
    skipped = [{"id": "skipped", "plan_id": plan_id, "skip_reason": settings["skip_reason"]}] \
        if "skip_reason" in settings else []
    return user_id, dict(comparison=DayComparison([], []), skipped=skipped, recovery=settings.get("recovery"),
                         cycle=settings.get("cycle"), now=LEG_NOW, missed_run=False)


def _strength_days(database, user_id):
    return {row["id"]: row for row in database.execute(
        "SELECT id, status, session_type, title, steps_json, why_today, strength_progress_json FROM workouts"
        " WHERE user_id = ? AND type = 'strength'", (user_id,))}


def _assert_reason_never_said(lines, rows):
    texts = [*lines, *(f"{row['title']} {row['why_today']}" for row in rows)]
    assert not any(word in text.lower() for text in texts
                   for word in ("hurt", "pain", "injur", "cycle", "period", "recover"))


@pytest.mark.parametrize("signal", list(LEG_DAY_SIGNALS))
def test_each_easing_signal_swaps_an_unsent_leg_day_in_its_days_to_the_plans_upper_body_workout(backend_db, signal):
    database, backend_name, _, _ = backend_db
    user_id, night = _leg_days_in_an_easy_window(database, signal, upper_core=True)
    before = _strength_days(database, user_id)

    outcome = apply_nightly_plan_changes(database, user_id, LEG_NIGHT, **night)

    after = _strength_days(database, user_id)
    swapped = after["swap"]
    assert (swapped["status"], swapped["session_type"], swapped["title"], swapped["steps_json"]) == (
        "planned", "upper_core", "Upper body & core strength", "upper newer"), (backend_name, signal)
    assert swapped["why_today"] == "Changed to upper body & core tonight."
    assert swapped["strength_progress_json"] is None
    # Sent to the GM2, already done, or after the easy days: never changed.
    assert {key: after[key] for key in ("sent", "done", "outside")} == {
        key: before[key] for key in ("sent", "done", "outside")}
    assert "run_nightly: 1 leg day(s) changed to upper body & core" in outcome.lines
    _assert_reason_never_said(outcome.lines, after.values())
    # A rerun the same night finds no leg day left to change.
    rerun = apply_nightly_plan_changes(database, user_id, LEG_NIGHT, **night)
    assert not any("leg day" in line for line in rerun.lines)
    assert _strength_days(database, user_id) == after


@pytest.mark.parametrize("dry_run, line", [
    (False, "run_nightly: 1 leg day(s) taken off"),
    (True, "run_nightly: would take 1 leg day(s) off"),
], ids=["saved", "practice run"])
def test_a_leg_day_in_poor_recoverys_days_is_taken_off_when_the_plan_has_no_upper_body_workout(backend_db, dry_run,
                                                                                               line):
    database, backend_name, _, _ = backend_db
    user_id, night = _leg_days_in_an_easy_window(database, "recovery", upper_core=False)
    before = _strength_days(database, user_id)

    outcome = apply_nightly_plan_changes(database, user_id, LEG_NIGHT, dry_run=dry_run, **night)

    after = _strength_days(database, user_id)
    expected = dict(before, swap=dict(before["swap"], status="replaced")) if not dry_run else before
    assert after == expected, backend_name
    assert line in outcome.lines


def test_a_leg_day_the_missed_run_rule_slides_into_poor_recoverys_days_becomes_upper_body(backend_db):
    # Tue 24 Nov: she skipped today's leg day as too busy, so it moves to Wed 25 (a rest day), inside poor recovery's
    # easy days: the moved copy (a new row) becomes upper body and core the same night.
    database, backend_name, _, _ = backend_db
    night, now = date(2026, 11, 24), datetime(2026, 11, 24, 22, tzinfo=MELBOURNE)
    user_id, plan_id = seed_user_with_plan(database, dict(EASY_30, day="2026-11-27"), strength_days_per_week=2)
    database.batch([
        strength_workout_row(user_id, plan_id, day="2026-11-23", focus="upper_core", title="Upper body & core strength",
                             steps_json="upper newer", status="completed"),
        strength_workout_row(user_id, plan_id, day=night.isoformat(), status="skipped", strength_id="gym",
                             steps_json="legs planned", skip_reason="too-busy"),
    ])

    outcome = apply_nightly_plan_changes(database, user_id, night, DayComparison([], []), [], POOR_RECOVERY, None,
                                         now)

    [moved] = database.execute("SELECT id, session_type, steps_json FROM workouts WHERE type = 'strength'"
                               " AND scheduled_date = '2026-11-25' AND status = 'planned'")
    assert (moved["id"] != "gym", moved["session_type"], moved["steps_json"]) == (True, "upper_core", "upper newer"), (
        backend_name, outcome.lines)
    assert "run_nightly: 1 leg day(s) changed to upper body & core" in outcome.lines
