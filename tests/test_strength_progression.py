"""The next strength session's weights and reps from what she lifted last time (`backend/strength_progression.py`)."""

import json

import pytest

from backend.strength_progression import (
    apply_strength_progression, exercise_ceilings_kg, next_exercise, progress_lines,
)
from tests.support.core_rows import (
    feedback_row, seed_user_with_plan, strength_push_rows, strength_workout_row, workout_row,
)
from tests.support.strength_replies import sample_strength_workout, save_shortlist_and_strength_day
from tests.support.health_summaries import LUTEAL_CYCLE, POOR_RECOVERY
from tests.support.strength_sets import save_sets, save_session


def _rope(weight=5, reps=10, sets=3):
    """A rope exercise as a strength day's `steps_json` holds it (speediance-cli's plan format)."""
    return {"id": 301, "title": "Tricep Rope Pushdown",
            "sets": [{"reps": reps, "weight": weight, "mode": 1, "rest": 60} for _ in range(sets)]}


def _session(day, done, planned_weight=5, planned_reps=10, held=False, planned_sets=None, goal="running"):
    """One past session of the rope exercise: `done` is (reps_done, weight_kg) a set, planned at `planned_weight`
    (`planned_sets` of them, default one a set done), in a workout written for `goal`."""
    return {"date": day, "held": held, "goal": goal,
            "planned_sets": _rope(planned_weight, planned_reps, planned_sets or len(done))["sets"],
            "sets": [{"target_reps": planned_reps, "reps_done": reps, "weight_kg": weight} for reps, weight in done]}


HIT = [(10, 5), (10, 5), (10, 5)]
MISSED = [(10, 5), (8, 5), (6, 5)]


@pytest.mark.parametrize("goal, planned_reps, history, held, after_break, weight, reps, reason", [
    ("running", 10, [], False, False, 5, 10, "first_time"),
    ("running", 10, [_session("2026-12-30", HIT)], False, False, 5.5, 10, "step_weight"),
    # Her own raise to more than double is kept, with no step on top.
    ("running", 10, [_session("2026-12-30", [(10, 5), (10, 11), (10, 11)])], False, False, 11, 10, "raised"),
    ("running", 10, [_session("2026-12-30", [(10, 5), (10, 6), (7, 6)])], False, False, 6, 10, "raised_missed"),
    # The weight she finished on is her last set with reps done, never a skipped set saved at 0.
    ("running", 10, [_session("2026-12-30", [(10, 6), (10, 6), (0, 0)])], False, False, 6, 10, "raised_missed"),
    ("running", 10, [_session("2026-12-30", [(10, 5), (10, 4), (10, 4)])], False, False, 4, 10, "lowered"),
    ("running", 10, [_session("2026-12-30", MISSED)], False, False, 5, 10, "held_missed"),
    ("running", 10, [_session("2026-12-30", MISSED), _session("2026-12-27", MISSED)], False, False, 4.5, 10, "down"),
    # A miss on an eased session never counts towards two in a row.
    ("running", 10, [_session("2026-12-30", MISSED), _session("2026-12-27", MISSED, held=True)], False, False,
     5, 10, "held_missed"),
    # Reps not counted (NULL) are never a miss.
    ("running", 10, [_session("2026-12-30", [(10, 5), (None, 5), (10, 5)])], False, False, 5.5, 10, "step_weight"),
    ("running", 10, [_session("2026-12-30", HIT)], True, False, 5, 10, "held_easy"),
    ("running", 10, [_session("2026-12-30", HIT)], False, True, 4.5, 10, "after_break"),
    # A reading above the rope's 25 kg cap changes nothing.
    ("running", 10, [_session("2026-12-30", [(10, 30), (10, 30), (10, 30)])], False, False, 5, 10, "unreadable"),
    ("tone", 12, [_session("2026-12-30", [(12, 5)] * 3, planned_reps=12, goal="tone")], False, False, 5, 13, "step_reps"),
    ("tone", 15, [_session("2026-12-30", [(15, 5)] * 3, planned_reps=15, goal="tone")], False, False, 5.5, 10, "step_weight"),
    # A coach workout past the top: heavier and back to 10, never more reps.
    ("tone", 20, [_session("2026-12-30", [(20, 5)] * 3, planned_reps=20, goal="tone")], False, False, 5.5, 10, "step_weight"),
    # Fewer sets done than planned is a miss.
    ("running", 10, [_session("2026-12-30", [(10, 5), (10, 5)], planned_sets=3)], False, False, 5, 10,
     "held_missed"),
    # Never above the rope's 25 kg cap, and never under one step; a step the limits undo isn't called a step.
    ("running", 10, [_session("2026-12-30", [(10, 25)] * 3, planned_weight=25)], False, False, 25, 10, "at_limit"),
    ("running", 10, [_session("2026-12-30", [(10, 0.5)] * 3, planned_weight=0.5)], False, True, 0.5, 10, "at_limit"),
    # Tone at the cap with every set at the top: no heavier, so reps stay at 15 rather than dropping to 10.
    ("tone", 15, [_session("2026-12-30", [(15, 25)] * 3, planned_weight=25, planned_reps=15, goal="tone")], False,
     False, 25, 15, "at_limit"),
    ("running", 10, [_session("2026-12-30", [(10, 0.3)] * 3)], False, False, 0.5, 10, "lowered"),
    # A read within half a step of the planned weight (the machine's unit rounding) is the planned weight.
    ("running", 10, [_session("2026-12-30", [(10, 4.9)] * 3)], False, False, 5.5, 10, "step_weight"),
    # Tone after a switch from a running workout (3 × 8): the upcoming tone workout's 12 reps stand, no step up.
    ("tone", 12, [_session("2026-12-30", [(8, 5)] * 3, planned_reps=8)], False, False,
     5, 12, "new_reps"),
])
def test_next_session_follows_what_she_lifted_last_time(goal, planned_reps, history, held, after_break,
                                                        weight, reps, reason):
    planned = _rope(reps=planned_reps)

    sets, got_reason = next_exercise(history, planned, "tricep_rope", goal, held, after_break)

    assert got_reason == reason
    assert [(s["weight"], s["reps"]) for s in sets] == [(weight, reps)] * 3
    assert [(s["mode"], s["rest"]) for s in sets] == [(1, 60)] * 3


def _weights(database, workout_id):
    [row] = database.execute("SELECT steps_json, strength_progress_json FROM workouts WHERE id = ?", (workout_id,))
    plan = json.loads(row["steps_json"])
    return ({exercise["id"]: [s["weight"] for s in exercise["sets"]] for exercise in plan["exercises"]},
            row["strength_progress_json"])


def test_upcoming_unsent_strength_days_get_her_next_weights_once(backend_db):
    """After a leg day where she hit every squat rep at 8 kg and raised the deadlift from 3 to 7 kg herself, the next
    unsent leg day starts the squat one step up and the deadlift where she finished; a day already sent keeps its
    workout, a dry run writes nothing and a rerun changes nothing."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    save_shortlist_and_strength_day(database, user_id, plan_id, "2027-01-02", strength_id="next-day")
    workout = json.dumps(sample_strength_workout())
    database.batch([
        strength_workout_row(user_id, plan_id, day="2026-12-30", strength_id="last-time", status="completed",
                             steps_json=workout),
        strength_workout_row(user_id, plan_id, day="2027-01-04", strength_id="sent-day", steps_json=workout),
        *strength_push_rows(user_id, "sent-day", "2027-01-04"),
    ])
    save_sets(database, user_id, "last-time", "2026-12-30", [
        (0, 0, 201, "Jumping Jack", 20, 20, 0, 0),
        *[(1, i, 202, "Barbell Back Squat", 10, 10, 8, 80) for i in range(3)],
        (2, 0, 203, "Single-Arm Romanian Deadlift", 10, 10, 3, 30),
        (2, 1, 203, "Single-Arm Romanian Deadlift", 10, 10, 7, 70),
        (2, 2, 203, "Single-Arm Romanian Deadlift", 10, 10, 7, 70),
        *[(3, i, 206, "Plank", 10, 10, 0, 0) for i in range(3)],
    ])
    before = _weights(database, "next-day")

    dry_lines = apply_strength_progression(database, user_id, "2026-12-31", dry_run=True)
    assert _weights(database, "next-day") == before

    lines = apply_strength_progression(database, user_id, "2026-12-31")
    weights, progress_json = _weights(database, "next-day")
    assert weights == {201: [0], 202: [9, 9, 9], 203: [7, 7, 7], 206: [0, 0, 0]}
    progress = json.loads(progress_json)
    assert progress["held"] is False
    assert progress["exercises"]["202"]["reason"] == "step_weight"
    assert progress["exercises"]["203"]["reason"] == "raised"
    assert _weights(database, "sent-day")[0] == {201: [0], 202: [8, 8, 8], 203: [3, 3, 3], 206: [0, 0, 0]}
    assert not any("kg" in line for line in [*dry_lines, *lines])

    apply_strength_progression(database, user_id, "2026-12-31")
    assert _weights(database, "next-day") == (weights, progress_json)


def _legs(squat_weight=8, squat_reps=10, warm_up_rest=30):
    """A leg day in speediance-cli's plan format: a bodyweight warm-up, then 3 sets of squats and deadlifts."""
    def sets(count, reps, weight, rest):
        return [{"reps": reps, "weight": weight, "mode": 1, "rest": rest} for _ in range(count)]
    return {"name": "Cadence · Legs", "exercises": [
        {"id": 201, "title": "Jumping Jack", "sets": sets(1, 20, 0, warm_up_rest)},
        {"id": 202, "title": "Barbell Back Squat", "sets": sets(3, squat_reps, squat_weight, 90)},
        {"id": 203, "title": "Single-Arm Romanian Deadlift", "sets": sets(3, 10, 3, 90)}]}


def _hit_every_rep(database, user_id, plan_id, day, workout):
    """A done leg day on `day` holding `workout`, with every planned rep saved done at its planned weight."""
    strength_id = f"done-{day}"
    database.execute(*strength_workout_row(user_id, plan_id, day=day, strength_id=strength_id, status="completed",
                                           steps_json=json.dumps(workout)))
    save_sets(database, user_id, strength_id, day, [
        (index, set_index, exercise["id"], exercise["title"], one["reps"], one["reps"], one["weight"], 0)
        for index, exercise in enumerate(workout["exercises"]) for set_index, one in enumerate(exercise["sets"])])


def _sets_of(database, workout_id, exercise_id):
    [row] = database.execute("SELECT steps_json FROM workouts WHERE id = ?", (workout_id,))
    [exercise] = [e for e in json.loads(row["steps_json"])["exercises"] if e["id"] == exercise_id]
    return {(one["weight"], one["reps"]) for one in exercise["sets"]}


@pytest.mark.parametrize("last_session, hurt_on, squat_each_day", [
    (None, None, {(8, 10)}),  # no saved results: nothing changes
    ("2026-12-28", None, {(9, 10)}),  # 5 days before the focus's first upcoming day: no break, even 23 days out
    ("2026-12-10", None, {(7, 10)}),  # 23 days: every day of the focus starts a step lower
    ("2026-12-28", "2026-12-30T10:00:00+00:00", None),  # "Something hurts": no step up in the 3 days after
])
def test_a_break_or_pain_holds_her_next_weights_back(backend_db, last_session, hurt_on, squat_each_day):
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    save_shortlist_and_strength_day(database, user_id, plan_id, "2027-01-02", strength_id="soon",
                                    steps_json=json.dumps(_legs()))
    database.execute(*strength_workout_row(user_id, plan_id, day="2027-01-20", strength_id="later",
                                           steps_json=json.dumps(_legs())))
    if last_session:
        _hit_every_rep(database, user_id, plan_id, last_session, _legs())
    if hurt_on:
        database.batch([workout_row(user_id, plan_id, day="2026-12-30", status="completed", workout_id="run"),
                        feedback_row(user_id, "run", "hard", hurts_at=hurt_on)])

    apply_strength_progression(database, user_id, "2026-12-31")

    if squat_each_day is None:  # held only inside the window
        assert (_sets_of(database, "soon", 202), _sets_of(database, "later", 202)) == ({(8, 10)}, {(9, 10)})
        [soon] = database.execute("SELECT strength_progress_json FROM workouts WHERE id = 'soon'")
        assert json.loads(soon["strength_progress_json"])["exercises"]["202"]["reason"] == "held_easy"
    else:
        assert _sets_of(database, "soon", 202) == _sets_of(database, "later", 202) == squat_each_day


@pytest.mark.parametrize("deadlift_kg, deadlift_next, deadlift_line", [
    (3, {(3.5, 10)}, "Up to 3.5 kg: you hit every rep last time."),
    # [A6] At the single handle's 15 kg cap the fit's weight step can't happen: no line claims one.
    (15, {(15, 10)}, None),
])
def test_a_tone_rep_rise_that_no_longer_fits_the_session_steps_the_weight_instead_last_exercise_first(
        backend_db, deadlift_kg, deadlift_next, deadlift_line):
    """A 17-min session (1020 s) holds the workout (1008 s) plus one exercise's rep rise (12 s), not two: the
    deadlift, last, goes up a weight step with its reps kept, and the squat gets its extra rep."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, strength_goal="tone", strength_session_minutes=17)
    workout = _legs(warm_up_rest=13)
    for one in workout["exercises"][2]["sets"]:
        one["weight"] = deadlift_kg
    save_shortlist_and_strength_day(database, user_id, plan_id, "2027-01-02", strength_id="next",
                                    steps_json=json.dumps(workout))
    _hit_every_rep(database, user_id, plan_id, "2026-12-30", workout)

    apply_strength_progression(database, user_id, "2026-12-31")

    assert (_sets_of(database, "next", 202), _sets_of(database, "next", 203)) == ({(8, 11)}, deadlift_next)
    [row] = database.execute("SELECT strength_progress_json FROM workouts WHERE id = 'next'")  # [A4]
    lines = progress_lines(row["strength_progress_json"])
    assert (lines.get("202"), lines.get("203")) == ("Up to 11 reps: you hit every rep last time.", deadlift_line)


def _barbell(weight=10, reps=10):
    return {"id": 202, "title": "Barbell Back Squat",
            "sets": [{"reps": reps, "weight": weight, "mode": 1, "rest": 90} for _ in range(3)]}


def test_a_half_kilo_raise_on_the_barbell_is_where_she_starts_next_time():  # [A2]
    """She raised the barbell from 10 to 12.5 kg herself and hit every rep: the next session starts at 12.5 kg, so she
    never has to raise it again (the card's goal). Cadence's own step is 1 kg; her raise needn't be on that grid."""
    last = {"date": "2026-12-30", "held": False, "planned_sets": _barbell()["sets"],
            "sets": [{"target_reps": 10, "reps_done": 10, "weight_kg": 12.5}] * 3}

    sets, reason = next_exercise([last], _barbell(), "barbell", "running", False, False)

    assert (reason, {s["weight"] for s in sets}) == ("raised", {12.5})


def test_after_switching_to_tone_the_coach_workouts_reps_are_not_dropped_to_last_running_sessions():  # [A3]
    """Her last squat session was a running-goal 6-rep workout, all hit. She switched to tone, and the coach rewrote the
    upcoming day at 12 reps: progression must not pull it back to 7 reps (last time's plus one)."""
    last = {"date": "2026-12-30", "held": False, "planned_sets": _barbell(reps=6)["sets"],
            "sets": [{"target_reps": 6, "reps_done": 6, "weight_kg": 10}] * 3}

    sets, _ = next_exercise([last], _barbell(weight=8, reps=12), "barbell", "tone", False, False)

    assert min(s["reps"] for s in sets) >= 12


@pytest.mark.parametrize("summary_reader, summary", [
    ("summarise_recovery", POOR_RECOVERY),
    ("summarise_cycle", LUTEAL_CYCLE),
])
def test_poor_recovery_or_her_cycles_easy_days_hold_the_next_weights(backend_db, monkeypatch, summary_reader,
                                                                     summary):  # [A1]
    """Every squat rep hit at 8 kg, but tonight she's in poor recovery or her cycle's easy window (3 days): the day
    inside it stays at 8 kg and is saved held; the day after the window still steps up."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    save_shortlist_and_strength_day(database, user_id, plan_id, "2027-01-02", strength_id="soon",
                                    steps_json=json.dumps(_legs()))
    database.execute(*strength_workout_row(user_id, plan_id, day="2027-01-06", strength_id="later",
                                           steps_json=json.dumps(_legs())))
    _hit_every_rep(database, user_id, plan_id, "2026-12-28", _legs())
    monkeypatch.setattr(f"backend.strength_progression.{summary_reader}", lambda *args, **kwargs: summary)

    apply_strength_progression(database, user_id, "2026-12-31")

    assert (_sets_of(database, "soon", 202), _sets_of(database, "later", 202)) == ({(8, 10)}, {(9, 10)})
    [soon] = database.execute("SELECT strength_progress_json FROM workouts WHERE id = 'soon'")
    assert json.loads(soon["strength_progress_json"])["held"] is True


@pytest.mark.parametrize("day, status, plan_status", [
    ("2026-12-31", "planned", "active"),  # today's
    ("2027-01-02", "skipped", "active"),
    ("2027-01-02", "planned", "paused"),
])
def test_todays_skipped_and_paused_plans_strength_days_keep_their_weights(backend_db, day, status,
                                                                         plan_status):  # [A6]
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database, status=plan_status)
    save_shortlist_and_strength_day(database, user_id, plan_id, day, strength_id="kept", status=status,
                                    steps_json=json.dumps(_legs()))
    _hit_every_rep(database, user_id, plan_id, "2026-12-28", _legs())

    apply_strength_progression(database, user_id, "2026-12-31")

    assert _sets_of(database, "kept", 202) == {(8, 10)}


def test_a_reading_above_the_cap_or_a_set_with_no_reps_never_raises_the_coachs_ceiling(backend_db):  # [A13]
    """Squats done at 8 kg, plus a 60 kg barbell reading (over the 40 kg cap) and a 20 kg set with 0 reps: the coach may
    plan the squat at 9 kg at most. A deadlift known only from a bad reading gets no ceiling of its own."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    save_shortlist_and_strength_day(database, user_id, plan_id, "2027-01-02")
    save_session(database, user_id, plan_id, "2026-12-30", [
        (0, 0, 202, "Barbell Back Squat", 10, 10, 8, 80),
        (0, 1, 202, "Barbell Back Squat", 10, 10, 60, 600),
        (0, 2, 202, "Barbell Back Squat", 10, 0, 20, 0),
        (1, 0, 203, "Single-Arm Romanian Deadlift", 10, 10, 90, 900),
    ])

    assert exercise_ceilings_kg(database, user_id) == {202: 9}


def test_an_eased_first_session_missed_never_counts_towards_two_misses_in_a_row(backend_db, monkeypatch):  # [A7]
    """Her very first leg day fell in poor recovery and she missed reps; the next (not eased) she missed too. That's one
    counted miss, so the squat stays at 8 kg rather than dropping a step."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    save_shortlist_and_strength_day(database, user_id, plan_id, "2027-01-02", strength_id="first",
                                    steps_json=json.dumps(_legs()))
    database.execute(*strength_workout_row(user_id, plan_id, day="2027-01-06", strength_id="second",
                                           steps_json=json.dumps(_legs())))
    database.execute(*strength_workout_row(user_id, plan_id, day="2027-01-10", strength_id="third",
                                           steps_json=json.dumps(_legs())))
    short = [(1, i, 202, "Barbell Back Squat", 10, 6, 8, 48) for i in range(3)]
    with monkeypatch.context() as patch:  # the night before her first leg day: poor recovery
        patch.setattr("backend.strength_progression.summarise_recovery", lambda *args, **kwargs: POOR_RECOVERY)
        apply_strength_progression(database, user_id, "2027-01-01")
    database.execute("UPDATE workouts SET status = 'completed' WHERE id = 'first'")
    save_sets(database, user_id, "first", "2027-01-02", short)
    apply_strength_progression(database, user_id, "2027-01-05")
    database.execute("UPDATE workouts SET status = 'completed' WHERE id = 'second'")
    save_sets(database, user_id, "second", "2027-01-06", short)

    apply_strength_progression(database, user_id, "2027-01-09")

    assert _sets_of(database, "third", 202) == {(8, 10)}


@pytest.mark.parametrize("last_goal, last_minutes, squat_reps", [
    ("running", 30, {12}),  # a goal switch: the new tone workout's 12 reps stand
    ("tone", 45, {12}),  # a length change: likewise
    ("tone", 30, {9}),  # same goal and length: last time's 8 reps plus one
])
def test_tone_reps_carry_on_only_from_a_saved_workout_of_the_same_goal_and_length(backend_db, last_goal,
                                                                                  last_minutes, squat_reps):  # [A4]
    """Her last leg day (8 reps, all hit) was saved with its goal and length; the upcoming tone day (30 min) holds a
    12-rep squat. Only a workout saved for tone and 30 min carries its reps on."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    database.execute("UPDATE plans SET strength_goal = 'tone', strength_session_minutes = 30 WHERE id = ?", (plan_id,))
    save_shortlist_and_strength_day(database, user_id, plan_id, "2027-01-02", strength_id="next", session_minutes=30,
                                    strength_goal="tone", steps_json=json.dumps(_legs(squat_reps=12)))
    database.execute(*strength_workout_row(user_id, plan_id, day="2026-12-28", strength_id="done", status="completed",
                                           session_minutes=last_minutes, strength_goal=last_goal,
                                           steps_json=json.dumps(_legs(squat_reps=8))))
    save_sets(database, user_id, "done", "2026-12-28", [(1, i, 202, "Barbell Back Squat", 8, 8, 8, 64)
                                                         for i in range(3)])

    apply_strength_progression(database, user_id, "2026-12-31")

    assert {reps for _, reps in _sets_of(database, "next", 202)} == squat_reps


@pytest.mark.parametrize("squat_kg, squat_next, squat_line", [
    (8, 9, "Up to 9 kg: you hit every rep last time."),
    # At the barbell's 40 kg cap the weight can't go up, so the page mustn't say it did.
    (40, 40, None),
])
def test_the_strength_pages_line_names_the_weight_she_lifts_next(backend_db, squat_kg, squat_next,
                                                                  squat_line):  # [A1] [A2]
    """After a leg day with every rep hit (the deadlift raised from 3 to 7 kg by her), each line the strength page
    shows is the weight the next day's sets now hold, and never claims a step up that didn't happen."""
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    workout = _legs(squat_weight=squat_kg)
    save_shortlist_and_strength_day(database, user_id, plan_id, "2027-01-02", strength_id="next",
                                    steps_json=json.dumps(workout))
    _hit_every_rep(database, user_id, plan_id, "2026-12-30", workout)
    database.execute("UPDATE strength_sets SET weight_raw = 7 WHERE exercise_id = 203 AND set_index > 0")

    apply_strength_progression(database, user_id, "2026-12-31")

    [row] = database.execute("SELECT strength_progress_json FROM workouts WHERE id = 'next'")
    lines = progress_lines(row["strength_progress_json"])
    assert _sets_of(database, "next", 202) == {(squat_next, 10)}
    assert lines.get("202") == squat_line
    assert (lines["203"], _sets_of(database, "next", 203)) == ("7 kg: where you finished last time.", {(7, 10)})
    assert "201" not in lines  # the bodyweight warm-up says nothing


@pytest.mark.parametrize("progress_json", [
    None, "not json", "[]", '{"exercises": []}', '{"exercises": {"202": "step_weight"}}',
    '{"exercises": {"202": {"reason": "step_weight"}}}',  # no weight saved
    '{"exercises": {"202": {"reason": "step_reps", "weightKg": 8, "reps": null}}}',  # no reps saved
    '{"exercises": {"202": {"reason": "new_reps", "weightKg": 8, "reps": 12}}}',  # a goal change, not a step
])
def test_a_missing_or_unreadable_reason_shows_no_line(progress_json):  # [A3]
    assert progress_lines(progress_json) == {}
