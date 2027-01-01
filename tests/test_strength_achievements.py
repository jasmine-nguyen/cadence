"""Achievements found in her saved GM2 results (`backend/strength_achievements.py`).

Seams: `save_new_achievements(database, user_id, today, workout_ids, dry_run)`, and the rules through
`find_achievements(sets, strength_days, new_ids, today)`. Her sets are saved straight into
`strength_sets`, as the nightly results step leaves them; only Turso is faked (`backend_db`).
"""

from datetime import date, timedelta

import pytest

from backend.strength_achievements import find_achievements, save_new_achievements
from tests.support.core_rows import (
    adjustment_row, new_id, plan_row, seed_user_with_plan, strength_set_row, strength_workout_row, user_row,
)

FIRST_DAY = "2026-12-01"  # her first leg day
TONIGHT = date(2026, 12, 16)  # tonight's session, 15 days after the first
ROW, PRESS, SQUAT, JACKS = 301, 302, 303, 304


def _a_done_session(user_id, plan_id, workout_id, day, exercises):
    """A done strength day and its saved sets: `exercises` is [(exercise id, name, [(reps, weight), ...]), ...]."""
    rows = [strength_workout_row(user_id, plan_id, day=day, status="completed", strength_id=workout_id)]
    for exercise_index, (exercise_id, name, sets) in enumerate(exercises):
        rows += [strength_set_row(user_id, workout_id, day, exercise_index, set_index, exercise_id, name, reps, weight)
                 for set_index, (reps, weight) in enumerate(sets)]
    return rows


def _saved(database, user_id):
    return database.execute(
        "SELECT kind, achievement_key, workout_id, achieved_on, found_on, state, exercise_id, weight_raw, reps,"
        " baseline_weight_raw, count FROM strength_achievements WHERE user_id = ? ORDER BY rank DESC", (user_id,))


def test_a_heavier_or_longer_set_than_before_is_saved_quiet_once_and_a_first_time_never_counts(backend_db):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30")
    database.batch([
        *_a_done_session(user_id, plan_id, "first", FIRST_DAY, [
            (ROW, "Seated Row", [(10, 20), (10, 20)]),
            (PRESS, "Chest Press", [(8, 10)]),
            (JACKS, "Jumping Jack", [(None, 0)]),
        ]),
        *_a_done_session(user_id, plan_id, "tonight", TONIGHT.isoformat(), [
            (ROW, "Seated Row", [(8, 30), (10, 20)]),  # heavier: a best, and 50% over her first week
            (PRESS, "Chest Press", [(10, 10), (0, 12)]),  # more reps at the same weight; the 12 wasn't done
            (SQUAT, "Goblet Squat", [(10, 15)]),  # her first time: never a best
            (JACKS, "Jumping Jack", [(None, 0)]),  # not counted: never a best
        ]),
    ])

    # Practice finds them and writes nothing.
    assert save_new_achievements(database, user_id, TONIGHT, ["tonight"], dry_run=True) == [
        "strength: achievements would save 4"]
    assert _saved(database, user_id) == []

    assert save_new_achievements(database, user_id, TONIGHT, ["tonight"]) == ["strength: achievements saved 4"]
    rows = [dict(row) for row in _saved(database, user_id)]
    night = TONIGHT.isoformat()
    # Rarest first: her first session, then the gain, then the two bests (in either order).
    assert [row["kind"] for row in rows] == ["sessions", "gain", "best", "best"]
    sessions, gain, *bests = rows
    assert {key: sessions[key] for key in ("achievement_key", "workout_id", "achieved_on", "found_on", "count")} == {
        "achievement_key": "sessions:1", "workout_id": "first", "achieved_on": FIRST_DAY, "found_on": night,
        "count": 1}
    assert {key: gain[key] for key in ("achievement_key", "workout_id", "achieved_on", "exercise_id", "weight_raw",
                                       "baseline_weight_raw")} == {
        "achievement_key": f"gain:{ROW}:50", "workout_id": "tonight", "achieved_on": night, "exercise_id": ROW,
        "weight_raw": 30, "baseline_weight_raw": 20}
    assert sorted((b["achievement_key"], b["workout_id"], b["achieved_on"], b["exercise_id"], b["weight_raw"],
                   b["reps"]) for b in bests) == [
        (f"best:{ROW}:tonight", "tonight", night, ROW, 30, 8),
        (f"best:{PRESS}:tonight", "tonight", night, PRESS, 10, 10),
    ]
    assert {row["state"] for row in rows} == {"quiet"}  # none can ever be sent

    # A rerun the same night, or the next, adds nothing.
    save_new_achievements(database, user_id, TONIGHT, ["tonight"])
    save_new_achievements(database, user_id, date(2026, 12, 17), [])
    assert [dict(row) for row in _saved(database, user_id)] == rows


def _day(day, status="completed", moved=0, workout_id=None):
    return {"id": workout_id or f"s-{day}", "scheduled_date": day, "status": status, "moved": moved}


def _weeks_of_done_days(*mondays):
    """One done strength day on the Tuesday of each week starting on these Mondays."""
    return [_day((date.fromisoformat(monday) + timedelta(days=1)).isoformat()) for monday in mondays]


STREAK_NIGHT = date(2026, 12, 30)  # a Wednesday: the last week fully past is 21-27 December
FOUR_WEEKS = ("2026-11-30", "2026-12-07", "2026-12-14", "2026-12-21")


def _streaks(days):
    return [(row["achievement_key"], row["achieved_on"], row["count"])
            for row in find_achievements([], days, [], STREAK_NIGHT) if row["kind"] == "streak"]


@pytest.mark.parametrize("days, expected", [
    (_weeks_of_done_days(*FOUR_WEEKS), [("streak:2026-11-30:4", "2026-12-27", 4)]),
    (_weeks_of_done_days(*FOUR_WEEKS[1:]), []),  # 3 weeks
    # A week with no strength day neither continues nor breaks it.
    (_weeks_of_done_days("2026-11-23", *FOUR_WEEKS[1:]), [("streak:2026-11-23:4", "2026-12-27", 4)]),
    # A skip breaks it, and so does a past day still planned.
    (_weeks_of_done_days(*FOUR_WEEKS) + [_day("2026-12-09", "skipped")], []),
    (_weeks_of_done_days(*FOUR_WEEKS) + [_day("2026-12-24", "planned")], []),
    # A too-busy skip the night shifted a day later, and that copy done, counts as done.
    (_weeks_of_done_days(*FOUR_WEEKS) + [_day("2026-12-09", "skipped"), _day("2026-12-10", moved=1)],
     [("streak:2026-11-30:4", "2026-12-27", 4)]),
], ids=["four weeks", "three weeks", "an empty week between", "a skip", "a day left planned", "a shifted skip done"])
def test_a_streak_is_four_weeks_in_a_row_with_every_strength_day_done(days, expected):
    assert _streaks(days) == expected


def test_a_sessions_milestone_is_dated_on_the_session_that_reached_it():
    days = [_day(f"2026-12-{n:02d}") for n in range(1, 7)] + [_day("2026-12-07", "skipped")]
    found = [(row["achievement_key"], row["workout_id"], row["achieved_on"])
             for row in find_achievements([], days, [], date(2026, 12, 8)) if row["kind"] == "sessions"]
    assert found == [("sessions:5", "s-2026-12-05", "2026-12-05"), ("sessions:1", "s-2026-12-01", "2026-12-01")]


def _sets(workout_id, day, sets, exercise_id=ROW):
    return [{"workout_id": workout_id, "scheduled_date": day, "exercise_id": exercise_id, "exercise_name": "Seated Row",
             "reps_done": reps, "weight_raw": weight} for reps, weight in sets]


@pytest.mark.parametrize("earlier, tonight, tonight_day, expected", [
    # Bodyweight sets with counted reps earn no best, so no "0 kg" best is ever worded.
    ([(10, 0)], [(12, 0)], "2026-12-16", []),
    # A gain needs her first week to be at least 14 days older: 13 days is only a best.
    ([(10, 20)], [(10, 30)], "2026-12-14", ["best"]),
    ([(10, 20)], [(10, 40)], "2026-12-15", ["gain", "gain", "best"]),  # 100%: both steps
], ids=["bodyweight", "baseline too recent", "double"])
def test_a_best_needs_a_weight_and_a_gain_a_first_week_two_weeks_back(earlier, tonight, tonight_day, expected):
    sets = _sets("first", FIRST_DAY, earlier) + _sets("tonight", tonight_day, tonight)
    found = find_achievements(sets, [], ["tonight"], date.fromisoformat(tonight_day))
    assert [row["kind"] for row in found] == expected


# [A7] [A8] [A9] Only weeks fully past count, the last of them must have one, and rows come at every 4 weeks.
EIGHT_WEEKS = ("2026-11-02", "2026-11-09", "2026-11-16", "2026-11-23") + FOUR_WEEKS


@pytest.mark.parametrize("days, expected", [
    (_weeks_of_done_days(*EIGHT_WEEKS), [("streak:2026-11-02:8", "2026-12-27", 8)]),
    (_weeks_of_done_days(*EIGHT_WEEKS[3:]), []),  # 5 weeks: not a multiple of 4
    # This week (28 December on) isn't over yet: 3 past weeks and this one are no streak.
    (_weeks_of_done_days(*FOUR_WEEKS[1:], "2026-12-28"), []),
    # The last week fully past had no strength day: nothing new tonight.
    (_weeks_of_done_days("2026-11-23", *FOUR_WEEKS[:3]), []),
], ids=["eight weeks", "five weeks", "this week not over", "last week empty"])
def test_a_streak_counts_only_weeks_fully_past_up_to_the_last_one(days, expected):
    assert _streaks(days) == expected


# [A3] Through the database: the night's move of a too-busy skip is read from its adjustment.
@pytest.mark.parametrize("source, kind, streak", [
    ("nightly", "skip", True),
    ("nightly", "missed", True),
    ("nightly", "reschedule", False),  # a session the shift slid along: its old row is replaced, not skipped
    ("app_edit", "skip", False),
], ids=["nightly skip", "nightly miss", "nightly shift", "app edit"])
def test_a_skip_the_night_moved_and_she_then_did_keeps_her_streak(backend_db, source, kind, streak):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30")
    database.batch([
        *[strength_workout_row(user_id, plan_id, day=d["scheduled_date"], status="completed", strength_id=d["id"])
          for d in _weeks_of_done_days(*FOUR_WEEKS)],
        adjustment_row("moved", user_id, plan_id, source=source, kind=kind),
        strength_workout_row(user_id, plan_id, day="2026-12-09", status="skipped", strength_id="skipped"),
        strength_workout_row(user_id, plan_id, day="2026-12-10", status="completed", strength_id="copy",
                             adjustment_id="moved"),
    ])

    save_new_achievements(database, user_id, STREAK_NIGHT, [])

    keys = [row["achievement_key"] for row in _saved(database, user_id) if row["kind"] == "streak"]
    assert keys == (["streak:2026-11-30:4"] if streak else [])


# [A2] Another person's sets of the same exercise are never her history.
def test_another_persons_sets_never_count_as_her_earlier_sessions(backend_db):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, start_date="2026-11-30")
    other, other_plan = new_id(), new_id()
    database.batch([
        user_row(other), plan_row(other_plan, other),
        *_a_done_session(other, other_plan, "theirs", "2026-12-02", [(ROW, "Seated Row", [(10, 90)])]),
        *_a_done_session(user_id, plan_id, "first", FIRST_DAY, [(ROW, "Seated Row", [(10, 20)])]),
        *_a_done_session(user_id, plan_id, "tonight", TONIGHT.isoformat(), [(ROW, "Seated Row", [(10, 25)])]),
    ])

    save_new_achievements(database, user_id, TONIGHT, ["tonight"])

    assert [row["achievement_key"] for row in _saved(database, user_id) if row["kind"] == "best"] == [
        f"best:{ROW}:tonight"]
    assert _saved(database, other) == []


# [A1] A session whose results were saved late (a failed read retried) is no best when a later session she already
# did beat it, and [A11] two sessions saved the same night each compare with the one before.
@pytest.mark.parametrize("history, tonight, expected", [
    # 1 Dec 20, 10 Dec 30 saved before; 8 Dec 25 only saved tonight: she had already lifted 30.
    ([("first", FIRST_DAY, 20), ("later", "2026-12-10", 30)], [("late", "2026-12-08", 25)], []),
    ([("first", FIRST_DAY, 20)], [("mon", "2026-12-07", 25), ("wed", "2026-12-09", 30)],
     [f"best:{ROW}:mon", f"best:{ROW}:wed"]),
    # [A12] Her first time, saved late after a lighter later session: still her first time, never a best.
    ([("later", "2026-12-10", 20)], [("late", "2026-12-08", 25)], []),
], ids=["saved late", "two tonight", "first time saved late"])
def test_a_best_beats_every_session_she_had_already_done(history, tonight, expected):
    sets = [s for workout_id, day, weight in history + tonight for s in _sets(workout_id, day, [(10, weight)])]
    found = find_achievements(sets, [], [workout_id for workout_id, _, _ in tonight], date(2026, 12, 11))
    assert sorted(row["achievement_key"] for row in found if row["kind"] == "best") == expected
