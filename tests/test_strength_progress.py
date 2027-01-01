"""Strength progress from saved GM2 sets (`backend/strength_progress.py`): gains ranked, and an exercise's history.

Seams: `strength_insights(database, user_id, today)` and `read_exercise_history(database, user_id, exercise_id)`.
Only the database is a real boundary here (`backend_db`). The Insights reply's own test covers the locked state,
sessions needed, the week and month totals, the kg factor and other people's sets.
"""

from datetime import date

from backend.strength_progress import read_exercise_history, strength_insights
from tests.support.core_rows import new_id, seed_user_with_plan, strength_workout_row
from tests.support.strength_sets import save_session, save_sets

TODAY = date(2026, 12, 3)


def test_gains_rank_weight_rises_then_reps_rises_and_no_gain_shows_when_her_best_since_is_not_above_her_first(
    backend_db,
):
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database)
    # Per session: (exercise id, name, reps done, weight) → one set each.
    sessions = {
        "2026-11-02": [(301, "Bicep Curl", 10, 4), (302, "Plank", 10, 0), (303, "Seated Row", 10, 4),
                       (304, "Lat Pulldown", 10, 5)],
        "2026-11-09": [(301, "Bicep Curl", 10, 5), (302, "Plank", 15, 0), (303, "Seated Row", 11, 4),
                       (304, "Lat Pulldown", 10, 5)],
        "2026-11-16": [(301, "Bicep Curl", 10, 6), (302, "Plank", 20, 0), (303, "Seated Row", 12, 4),
                       (304, "Lat Pulldown", 12, 4)],  # lighter with more reps: not above her first
    }
    for day, sets in sessions.items():
        save_session(database, user_id, plan_id, day, [
            (index, 0, exercise_id, name, 10, reps, weight, 0)
            for index, (exercise_id, name, reps, weight) in enumerate(sets)])

    strength = strength_insights(database, user_id, TODAY)

    # Weight rise first (+50%), then the bodyweight reps rise (+100%, no weight share), then same-weight reps (+20%).
    assert strength["gains"] == [
        {"exerciseId": 301, "title": "Bicep Curl", "from": {"weightKg": 4, "reps": 10},
         "to": {"weightKg": 6, "reps": 10}, "weeks": 2},
        {"exerciseId": 302, "title": "Plank", "from": {"weightKg": 0, "reps": 10},
         "to": {"weightKg": 0, "reps": 20}, "weeks": 2},
        {"exerciseId": 303, "title": "Seated Row", "from": {"weightKg": 4, "reps": 10},
         "to": {"weightKg": 4, "reps": 12}, "weeks": 2},
    ], backend_name
    assert (strength["sessionsNeeded"], strength["readyExercises"]) == (0, 4)


def test_an_exercises_history_is_her_best_set_each_sessions_best_and_her_newest_five_sessions_with_uncounted_reps_kept(
    backend_db,
):
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database)
    # Six sessions of Seated Row (the 6 kg × 10 reached first on 16 Nov), each with an uncounted warm-up of it.
    for day, reps, weight in [("2026-11-02", 10, 4), ("2026-11-09", 10, 5), ("2026-11-16", 10, 6),
                              ("2026-11-23", 8, 6), ("2026-11-30", 10, 6), ("2026-12-01", 12, 5)]:
        save_session(database, user_id, plan_id, day, [(0, 0, 202, "Seated Row", 10, None, 0, 0),
                                                       (0, 1, 202, "Seated Row", 10, reps, weight, 0)])
    save_session(database, user_id, plan_id, "2026-12-02", [(0, 0, 203, "Goblet Squat", 10, 10, 20, 0)])

    history = read_exercise_history(database, user_id, 202)

    assert (history["id"], history["title"], history["sessionsNeeded"]) == (202, "Seated Row", 0), backend_name
    assert history["best"] == {"weightKg": 6, "reps": 10, "date": "2026-11-16"}
    assert [(point["date"], point["weightKg"], point["reps"]) for point in history["points"]] == [
        ("2026-11-02", 4, 10), ("2026-11-09", 5, 10), ("2026-11-16", 6, 10), ("2026-11-23", 6, 8),
        ("2026-11-30", 6, 10), ("2026-12-01", 5, 12)]
    assert [session["date"] for session in history["recent"]] == [
        "2026-12-01", "2026-11-30", "2026-11-23", "2026-11-16", "2026-11-09"]
    assert history["recent"][0]["sets"] == [{"reps": None, "weightKg": 0}, {"reps": 12, "weightKg": 5}]

    assert read_exercise_history(database, user_id, 203)["sessionsNeeded"] == 2
    assert read_exercise_history(database, user_id, 999) is None


def test_uncounted_sets_never_unlock_a_gain_and_this_weeks_sessions_count_done_or_saved_days_only(backend_db):
    # [A1] [A2] [A3] [A4]
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database)
    # Three sessions where Plank's reps were never counted (NULL) or none were done (0): no counted session of it.
    for day, reps in [("2026-11-02", None), ("2026-11-09", 0), ("2026-11-16", None)]:
        save_session(database, user_id, plan_id, day, [(0, 0, 302, "Plank", 10, reps, 0, 0)])
    # Lat Pulldown: 5 × 10, then 6 × 10 first on Tue 24 Nov and again on 1 Dec. Its gain runs to the first time.
    save_session(database, user_id, plan_id, "2026-11-17", [(1, 0, 304, "Lat Pulldown", 10, 10, 5, 50)], 50)
    save_session(database, user_id, plan_id, "2026-11-24", [(1, 0, 304, "Lat Pulldown", 10, 10, 6, 60)], 60)
    save_session(database, user_id, plan_id, "2026-12-01", [(1, 0, 304, "Lat Pulldown", 10, 10, 6, 60)], 60)
    # This week: a day she marked done by hand (no sets), a sent day still planned with saved sets, a planned day
    # with none (not done yet), and a skipped one. Only the first two are sessions; only saved sets count as kg.
    still_planned = new_id()
    database.batch([
        strength_workout_row(user_id, plan_id, day="2026-11-30", strength_id=new_id(), status="completed"),
        strength_workout_row(user_id, plan_id, day="2026-12-02", strength_id=still_planned,
                             strength_volume_raw=40),
        strength_workout_row(user_id, plan_id, day="2026-12-05", strength_id=new_id()),
        strength_workout_row(user_id, plan_id, day="2026-12-06", strength_id=new_id(), status="skipped"),
    ])
    save_sets(database, user_id, still_planned, "2026-12-02", [(0, 0, 305, "Row", 10, 10, 4, 40)])

    strength = strength_insights(database, user_id, TODAY)

    assert [gain["exerciseId"] for gain in strength["gains"]] == [304], backend_name
    assert strength["gains"][0]["weeks"] == 1
    assert (strength["sessionsThisWeek"], strength["volumeKgThisWeek"]) == (3, 100)
    assert strength["weeks"][-1] == {"start": "2026-11-30", "volumeKg": 100, "sessions": 2}
    history = read_exercise_history(database, user_id, 302)
    assert (history["best"], history["points"], history["sessionsNeeded"]) == (None, [], 3)


def test_the_card_counts_sessions_needed_from_counted_sessions_only(backend_db):
    # [A5] Three warm-ups with uncounted reps and one counted Seated Row: still 2 more to go, not 0.
    database, backend_name, _, _ = backend_db
    user_id, plan_id = seed_user_with_plan(database)
    for day in ("2026-11-02", "2026-11-09", "2026-11-16"):
        save_session(database, user_id, plan_id, day, [(0, 0, 201, "Jumping Jack", 20, None, 0, 0)])
    save_session(database, user_id, plan_id, "2026-11-23", [(1, 0, 202, "Seated Row", 10, 10, 8, 80)])

    strength = strength_insights(database, user_id, TODAY)

    assert (strength["dataReady"], strength["sessionsNeeded"], strength["gains"]) == (True, 2, []), backend_name
