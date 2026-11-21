"""The 5-minute benchmark result: metres covered in the benchmark's 5-minute effort.

The effort is its own step, so the watch records it as its own lap. The warm-up and cool-down walks
are also 5 minutes long, so they (the first and last laps) never count. The result is the one lap
between them that lasts 5 minutes; none or more than one, or no distance, saves nothing.

The lap keys (`lapList` → `lapItemList`, `totalTime` seconds, `distance` metres) are assumed until
one real benchmark run's detail is read.
"""

from backend.coros_client import CorosSession
from backend.db import Database
from backend.workout_comparison import DayComparison

BENCHMARK_SESSION_TYPE = "benchmark"
BENCHMARK_LAP_S = 300
LAP_TOLERANCE_S = 2  # the watch may run a second or so over

_SAVE_SQL = "UPDATE workouts SET benchmark_distance_m = ? WHERE id = ? AND user_id = ? AND status = 'done'"


def _number(value) -> float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def benchmark_distance_m(detail) -> int | None:
    """Metres in the single 5-minute lap between the first and last laps of a COROS activity detail."""
    lap_lists = (detail or {}).get("lapList") or []
    # shortcut: reads the first lap list only; check against a real run whether COROS adds others (e.g. per km).
    laps = (lap_lists[0].get("lapItemList") or []) if lap_lists else []
    efforts = [
        lap for lap in laps[1:-1]
        if (seconds := _number(lap.get("totalTime"))) is not None and abs(seconds - BENCHMARK_LAP_S) <= LAP_TOLERANCE_S
    ]
    if len(efforts) != 1:
        return None
    distance = _number(efforts[0].get("distance"))
    return round(distance) if distance is not None else None


def save_benchmark_results(
    database: Database, coros: CorosSession, user_id: str, planned: list[dict], comparison: DayComparison
) -> list[bool]:
    """Save the 5-minute distance on each done benchmark. Returns, per benchmark, whether one was saved."""
    benchmarks = {row["id"] for row in planned if row.get("session_type") == BENCHMARK_SESSION_TYPE}
    statements, saved = [], []
    for o in comparison.outcomes:
        if o.workout_id not in benchmarks or o.activity is None:
            continue
        distance = benchmark_distance_m(coros.read_activity_detail(o.activity["activity_id"], o.activity["sport_type"]))
        saved.append(distance is not None)
        if distance is not None:
            statements.append((_SAVE_SQL, (distance, o.workout_id, user_id)))
    if statements:
        database.batch(statements)
    return saved
