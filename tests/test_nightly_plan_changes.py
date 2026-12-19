"""The nightly check's plain-code plan changes (`backend/nightly_plan_changes.py`).

The whole night (the ease saved before the sync, the coach never asked) is covered through `run_nightly` in
tests/test_nightly.py; this file covers the save's all-or-nothing guard directly.
"""

import json
from datetime import date, datetime, timedelta

import pytest

from backend.coros_client import MELBOURNE
from backend.nightly_plan_changes import apply_nightly_plan_changes
from backend.workout_comparison import DayComparison
from tests.support.core_rows import save_adjustment, seed_user_with_plan
from tests.support.fake_coros_api import (
    INTERVALS_30, melbourne_day, melbourne_today, timed_run, walk_then_run_steps,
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
                                         {"poor": True, "easy_days": 3}, None, now, missed_run=False)

    assert outcome.changes is None, backend_name
    assert outcome.lines == ["run_nightly: the plan changed meanwhile (another change saved first); nothing saved"]
    [row] = database.execute("SELECT status, session_type FROM workouts WHERE id = 'intervals'")
    assert (row["status"], row["session_type"]) == ("planned", "intervals")
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []


def _skip_intervals_meanwhile(monkeypatch, database, where="id = 'intervals'"):
    """She skips tomorrow's intervals (or the planned run `where` picks) after the night read the week, just before
    its save."""
    from backend import nightly_plan_changes

    real = nightly_plan_changes.nightly_adjusted_tonight

    def skip_then_check(*args):
        database.execute("UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy'"
                         f" WHERE {where} AND status = 'planned'")
        return real(*args)

    monkeypatch.setattr(nightly_plan_changes, "nightly_adjusted_tonight", skip_then_check)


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
                                         {"poor": True, "easy_days": 3}, None, now, missed_run=False)

    assert (outcome.changes, outcome.lines) == (None, [line]), backend_name
    [row] = database.execute("SELECT status, session_type FROM workouts WHERE id = 'intervals'")
    assert (row["status"], row["session_type"]) == (status, "intervals")
    assert len(database.execute("SELECT id FROM adjustments WHERE source = 'nightly'")) == nightly_saved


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
    return {row["scheduled_date"]: (row["session_type"], round(row["planned_duration_s"] / 60))
            for row in database.execute(
                "SELECT scheduled_date, session_type, planned_duration_s FROM workouts WHERE plan_id = ?"
                " AND status = 'planned' AND scheduled_date BETWEEN '2026-11-22' AND '2026-11-28'", (plan_id,))}


def test_a_break_ease_beaten_by_her_skip_isnt_marked_handled_so_the_next_night_eases_it(backend_db, monkeypatch):
    # [A1] She skips the 24 Nov long run after the night read the week: nothing is eased, and the resume isn't marked
    # handled, so the next night before the first run back still eases it (capped by week 3's 25-min longest run).
    database, backend_name, _, _ = backend_db
    from backend.plan_pause import read_return_from_break

    user_id, plan_id = _resumed_after_a_break(database, ("2026-10-21", 25, "easy_run", "done"),
                                              ("2026-10-28", 30, "easy_run", "done"))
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

    user_id, plan_id = _resumed_after_a_break(database, ("2026-10-21", 25, "easy_run", "done"),
                                              ("2026-10-28", 30, "easy_run", "done"))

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

    user_id, plan_id = _resumed_after_a_break(database, ("2026-10-21", 50, "long_easy_run", "done"),
                                              ("2026-10-28", 30, "easy_run", "done"))
    database.execute("UPDATE workouts SET status = 'skipped', skip_reason = 'too-busy' WHERE plan_id = ?"
                     " AND scheduled_date = '2026-11-22' AND status = 'planned'", (plan_id,))
    assert read_return_from_break(database, user_id, BREAK_NIGHT) is not None  # 24 Nov is now the first run back

    outcome = apply_nightly_plan_changes(database, user_id, BREAK_NIGHT, DayComparison([], []), [], None, None,
                                         datetime.now(MELBOURNE), missed_run=False)

    assert outcome.changes is None, backend_name
    assert database.execute("SELECT id FROM adjustments WHERE source = 'nightly'") == []
    assert _week_back(database, plan_id) == {"2026-11-24": ("long_easy_run", 45)}
    assert read_return_from_break(database, user_id, BREAK_NIGHT) is None


def test_a_break_with_no_plan_week_before_it_is_capped_by_her_shortest_planned_run(backend_db):
    # [A3] Her last run was Tue 6 Oct, in plan week 1, so no plan week comes before the break: the baseline's
    # fallback (her shortest planned run in the plan, the 35-min done run) caps the week back, never the break
    # week's own 50-min missed run.
    database, backend_name, _, _ = backend_db

    user_id, plan_id = _resumed_after_a_break(database, ("2026-10-06", 35, "easy_run", "done"),
                                              ("2026-10-08", 50, "long_easy_run", "missed"))

    outcome = apply_nightly_plan_changes(database, user_id, BREAK_NIGHT, DayComparison([], []), [], None, None,
                                         datetime.now(MELBOURNE), missed_run=False)

    assert outcome.changes == 2, backend_name
    assert _week_back(database, plan_id) == {"2026-11-22": ("easy_run", 35), "2026-11-24": ("long_easy_run", 35)}


def test_a_break_night_in_her_cycle_window_saves_one_fatigue_change_held_easy_to_the_week_backs_end(backend_db):
    # [A4] Her cycle's window and the break both ease tonight: kind `fatigue` (the cycle isn't the only reason), one
    # adjustment, and the coach is held easy to the week back's last day (28 Nov), the later window's end.
    database, backend_name, _, _ = backend_db

    user_id, plan_id = _resumed_after_a_break(database, ("2026-10-21", 25, "easy_run", "done"),
                                              ("2026-10-28", 30, "easy_run", "done"))

    outcome = apply_nightly_plan_changes(database, user_id, BREAK_NIGHT, DayComparison([], []), [], None,
                                         {"phase": "luteal", "easy_days": 3}, datetime.now(MELBOURNE),
                                         missed_run=False)

    assert (outcome.changes, outcome.eased_until) == (2, date(2026, 11, 28)), backend_name
    assert [row["kind"] for row in database.execute(
        "SELECT kind FROM adjustments WHERE source = 'nightly' AND used_ai = 0")] == ["fatigue"]


@pytest.mark.parametrize("unplanned_min, held", [(10, False), (21, True)], ids=["under the level", "over it"])
def test_an_unplanned_run_is_weighed_by_the_weeks_planned_running_minutes_never_its_walks(backend_db, unplanned_min,
                                                                                          held):
    # The plan week (from 2 days ago): a 20-min run missed, today's walk-then-run done as planned (28 min on the
    # watch, 8 of them running) and another to come: a level of 36 running minutes. Today's run counts its 8 planned
    # running minutes, never its 28 on the watch (28 + 8 + 10 = 46 would be over): 8 + 8 + 10 = 26 fits,
    # 8 + 8 + 21 = 37 doesn't.
    database, backend_name, _, _ = backend_db
    walk_run = dict(title="Walk/run", session_type="walk_run", planned_duration_s=28 * 60,
                    steps_json=json.dumps(walk_then_run_steps(20, 8)))
    user_id, plan_id = seed_user_with_plan(
        database, dict(timed_run("Easy run", "easy_run", 20), day=melbourne_day(-2), status="missed"),
        dict(walk_run, day=melbourne_day(0), status="done", actual_duration_s=28 * 60),
        dict(walk_run, day=melbourne_day(2), workout_id="ahead"), start_date=melbourne_day(-9))
    unplanned = {"activity_id": "u1", "sport_type": 100, "minutes": unplanned_min}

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
    from tests.support.fake_coros_api import EASY_30

    return seed_user_with_plan(
        database, dict(EASY_30, day=melbourne_day(-2), status="missed"),
        dict(EASY_30, day=melbourne_day(0), status="done", actual_duration_s=1800),
        dict(EASY_30, day=melbourne_day(2), workout_id="later"), dict(EASY_30, day=melbourne_day(4), workout_id="last"),
        start_date=melbourne_day(-9))


@pytest.mark.parametrize("cycle, dry_run, verb", [
    (None, False, "held"),
    # Her cycle's window has nothing hard to ease: the hold is still a hold (kind fatigue), never a 'period' change.
    ({"phase": "luteal", "easy_days": 3}, False, "held"),
    (None, True, "would hold"),
], ids=["a hold", "a hold in her cycle window", "a practice run"])
def test_a_night_that_holds_the_week_after_an_unplanned_run_says_so_and_saves_one_fatigue_change(
    backend_db, cycle, dry_run, verb
):
    # [A1] 30 done + 40 unplanned + 60 still to come = 130 > 120: the two runs ahead are held (2 runs changed).
    database, backend_name, _, _ = backend_db
    user_id, plan_id = _week_with_an_unplanned_run(database)
    unplanned = {"activity_id": "u1", "sport_type": 100, "minutes": 40}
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
    unplanned = {"activity_id": "u1", "sport_type": 100, "minutes": 200}

    outcome = apply_nightly_plan_changes(database, user_id, melbourne_today(), DayComparison([], [unplanned]), [],
                                         None, None, datetime.now(MELBOURNE), missed_run=False)

    assert outcome.changes == 2, backend_name
    live = database.execute("SELECT scheduled_date, steps_json, planned_duration_s FROM workouts"
                            " WHERE plan_id = ? AND status = 'planned' ORDER BY scheduled_date", (plan_id,))
    assert [row["scheduled_date"] for row in live] == [melbourne_day(2), melbourne_day(4)]
    assert all(0 < whole_minutes(row).running < 30 for row in live)


def test_a_key_run_she_did_outside_the_plan_today_is_never_moved_to_be_run_again(backend_db):
    # [A4] She ran today's 30-min intervals without starting the watch entry: the plan run reads missed and a 30-min
    # unplanned run is the extra. She already ran it, so plain code must not move it to a later day (she'd run it
    # twice); the coach used to be told the same ("treat it as done and don't move").
    from backend.workout_comparison import WorkoutOutcome
    from tests.support.fake_coros_api import EASY_30

    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(
        database, dict(INTERVALS_30, day=melbourne_day(0), workout_id="today", status="missed"),
        dict(EASY_30, day=melbourne_day(2)), dict(EASY_30, day=melbourne_day(4)), start_date=melbourne_day(-9))
    comparison = DayComparison([WorkoutOutcome("today", "Intervals", "missed", None, 30, None, None)],
                               [{"activity_id": "u1", "sport_type": 100, "minutes": 30}])

    apply_nightly_plan_changes(database, user_id, melbourne_today(), comparison, [], None, None,
                               datetime.now(MELBOURNE))

    planned = database.execute("SELECT scheduled_date, session_type FROM workouts"
                               " WHERE plan_id = ? AND status = 'planned' ORDER BY scheduled_date", (plan_id,))
    assert [(row["scheduled_date"], row["session_type"]) for row in planned] == [
        (melbourne_day(2), "easy_run"), (melbourne_day(4), "easy_run")], backend_name
