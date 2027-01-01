"""Her strength progress from saved GM2 sets (`strength_sets`), for Insights' Strength card: each exercise compared
only with itself (same exercise id, weight as saved), week and month kg lifted, and an exercise's history.

A gain compares her first session of an exercise with her best set since (`strength_results.best_set`: heavier, or
more reps at the same weight), so a lighter session later never hides it. It needs `GAIN_MIN_SESSIONS` sessions with
counted reps; sets with reps not counted (bodyweight warm-ups) never count toward them. Weights become kg only through
`strength_results.weight_kg`. Plain code, read-only.

Health data: never print or log the weights, reps or exercise names.
"""

from datetime import date, timedelta

from backend.db import Database
from backend.strength_days import STRENGTH_SQL
from backend.strength_results import best_set, read_exercise_sets, weight_kg

GAIN_MIN_SESSIONS = 3
CHART_WEEKS = 8
CHART_MONTHS = 6
TOP_GAINS = 3
RECENT_SESSIONS = 5


def _sessions_by_exercise(rows: list[dict]) -> dict[int, dict]:
    """`read_exercise_sets` rows as exercise id → `{title, sessions}`, sessions oldest first:
    `{workout_id, date, sets, best}` (`best` None: no counted reps)."""
    exercises: dict[int, dict] = {}
    for row in rows:
        exercise = exercises.setdefault(row["exercise_id"], {"title": row["exercise_name"], "sessions": {}})
        exercise["title"] = row["exercise_name"]  # rows are oldest first: the newest name wins
        session = exercise["sessions"].setdefault(
            row["workout_id"], {"workout_id": row["workout_id"], "date": row["scheduled_date"], "sets": []})
        session["sets"].append(row)
    for exercise in exercises.values():
        exercise["sessions"] = list(exercise["sessions"].values())
        for session in exercise["sessions"]:
            session["best"] = best_set(session["sets"])
    return exercises


def _counted(sessions: list[dict]) -> list[dict]:
    return [session for session in sessions if session["best"] is not None]


def _sessions_needed(counts) -> int:
    return max(0, GAIN_MIN_SESSIONS - max(counts, default=0))


def _set_view(best: tuple[float, int]) -> dict:
    return {"weightKg": weight_kg(best[0]), "reps": best[1]}


def _gain(exercise_id: int, exercise: dict) -> dict | None:
    """First session against her best set since, or None (too few sessions, or nothing above the first)."""
    sessions = _counted(exercise["sessions"])
    if len(sessions) < GAIN_MIN_SESSIONS:
        return None
    first, later = sessions[0], sessions[1:]
    since = best_set([one for session in later for one in session["sets"]])
    if since is None or since <= first["best"]:
        return None
    reached = next(session for session in later if session["best"] == since)
    days = (date.fromisoformat(reached["date"]) - date.fromisoformat(first["date"])).days
    return {"exerciseId": exercise_id, "title": exercise["title"], "from": _set_view(first["best"]),
            "to": _set_view(since), "weeks": max(1, round(days / 7))}


def _share(start: float, end: float) -> float:
    return (end - start) / start if start else 0


def _gain_rank(gain: dict) -> tuple:
    """Biggest weight rise share first (0 from bodyweight), then reps rise share, then title."""
    start, end = gain["from"], gain["to"]
    return (-_share(start["weightKg"], end["weightKg"]), -_share(start["reps"], end["reps"]), gain["title"])


def _month_starts(today: date) -> list[date]:
    year, month = today.year, today.month
    starts = []
    for _ in range(CHART_MONTHS):
        starts.append(date(year, month, 1))
        year, month = (year, month - 1) if month > 1 else (year - 1, 12)
    return starts[::-1]


def _periods(database: Database, user_id: str, today: date, monday: date) -> tuple[list[dict], list[dict]]:
    """Kg lifted and sessions in each of the chart's Mon–Sun weeks and calendar months, oldest first: strength days
    with saved sets only."""
    mondays = [monday - timedelta(weeks=back) for back in range(CHART_WEEKS - 1, -1, -1)]
    months = _month_starts(today)
    rows = database.execute(
        f"SELECT scheduled_date, strength_volume_raw FROM workouts WHERE {STRENGTH_SQL} AND user_id = ?"
        " AND scheduled_date BETWEEN ? AND ?"
        " AND id IN (SELECT workout_id FROM strength_sets WHERE user_id = ?)",
        (user_id, min(mondays[0], months[0]).isoformat(), (monday + timedelta(days=6)).isoformat(), user_id))
    weeks = {day.isoformat(): [0, 0] for day in mondays}
    month_totals = {day.isoformat()[:7]: [0, 0] for day in months}
    for row in rows:
        day = date.fromisoformat(row["scheduled_date"])
        for bucket in (weeks.get((day - timedelta(days=day.weekday())).isoformat()),
                       month_totals.get(row["scheduled_date"][:7])):
            if bucket is not None:
                bucket[0] += row["strength_volume_raw"] or 0
                bucket[1] += 1
    return ([{"start": start, "volumeKg": weight_kg(raw), "sessions": count} for start, (raw, count) in weeks.items()],
            [{"month": month, "volumeKg": weight_kg(raw), "sessions": count}
             for month, (raw, count) in month_totals.items()])


def _her_exercise_ids(database: Database, user_id: str) -> list[int]:
    return [row["exercise_id"] for row in database.execute(
        "SELECT DISTINCT exercise_id FROM strength_sets WHERE user_id = ?", (user_id,))]


def strength_insights(database: Database, user_id: str, today: date) -> dict:
    """Insights' Strength card for `today` (her local date): locked (`no_sessions`) before her first saved session."""
    exercises = _sessions_by_exercise(read_exercise_sets(database, user_id, _her_exercise_ids(database, user_id)))
    if not exercises:
        return {"dataReady": False, "reason": "no_sessions"}
    monday = today - timedelta(days=today.weekday())
    weeks, months = _periods(database, user_id, today, monday)
    this_week = database.execute(
        f"SELECT COUNT(*) AS n FROM workouts WHERE {STRENGTH_SQL} AND user_id = ? AND scheduled_date BETWEEN ? AND ?"
        " AND (status = 'completed' OR id IN (SELECT workout_id FROM strength_sets WHERE user_id = ?))",
        (user_id, monday.isoformat(), (monday + timedelta(days=6)).isoformat(), user_id))[0]["n"]
    counts = [len(_counted(exercise["sessions"])) for exercise in exercises.values()]
    gains = [gain for exercise_id, exercise in exercises.items() if (gain := _gain(exercise_id, exercise))]
    return {
        "dataReady": True,
        "sessionsThisWeek": this_week,
        "volumeKgThisWeek": weeks[-1]["volumeKg"],
        "weeks": weeks,
        "months": months,
        "gains": sorted(gains, key=_gain_rank)[:TOP_GAINS],
        "sessionsNeeded": _sessions_needed(counts),
        "readyExercises": sum(count >= GAIN_MIN_SESSIONS for count in counts),
    }


def read_exercise_history(database: Database, user_id: str, exercise_id: int) -> dict | None:
    """One exercise's history for its page: `{id, title, best: {weightKg, reps, date} | None, points: [{date,
    weightKg, reps}] (each counted session's best, oldest first), recent: [{workoutId, date, sets: [{reps,
    weightKg}]}] (newest first, `reps` None: not counted), sessionsNeeded}`; None when she has no sets of it."""
    exercise = _sessions_by_exercise(read_exercise_sets(database, user_id, [exercise_id])).get(exercise_id)
    if exercise is None:
        return None
    sessions = exercise["sessions"]
    counted = _counted(sessions)
    best = best_set([one for session in counted for one in session["sets"]])
    best_date = next((session["date"] for session in counted if session["best"] == best), None)
    return {
        "id": exercise_id,
        "title": exercise["title"],
        "best": None if best is None else {**_set_view(best), "date": best_date},
        "points": [{"date": session["date"], **_set_view(session["best"])} for session in counted],
        "recent": [{"workoutId": session["workout_id"], "date": session["date"],
                    "sets": [{"reps": one["reps_done"], "weightKg": weight_kg(one["weight_raw"])}
                             for one in session["sets"]]}
                   for session in sessions[::-1][:RECENT_SESSIONS]],
        "sessionsNeeded": _sessions_needed([len(counted)]),
    }
