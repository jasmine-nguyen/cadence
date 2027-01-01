"""Strength progress from saved GM2 sets (`backend/strength_progress.py`): gains ranked, and an exercise's history.

Seams: `strength_insights(database, user_id, today)` and `read_exercise_history(database, user_id, exercise_id)`.
Only the database is a real boundary here (`backend_db`). The Insights reply's own test covers the locked state,
sessions needed, the week and month totals, the kg factor and other people's sets.
"""

from datetime import date

from backend.strength_progress import read_exercise_history, strength_insights
from tests.support.core_rows import seed_user_with_plan
from tests.support.strength_sets import save_session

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
