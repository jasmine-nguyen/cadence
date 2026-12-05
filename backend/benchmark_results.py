"""The 5-min benchmark's result: how far she got in its 5-minute steady effort, saved on the done workout.

The rule is strict, because COROS doesn't document a structured workout's laps and her first real benchmark
hasn't been checked yet (`benchmark_distance_m`): the planned steps must hold exactly one 5-minute steady step,
the run must have exactly one per-step lap group (not the 1 km auto-laps, not the whole run) with one lap per
planned step, and the lap at the steady step's place must last 5 minutes (±2 s). Anything else saves nothing.
A benchmark stopped before its last step has fewer laps than steps, so it saves nothing too.

The nightly check calls `save_benchmark_results` after saving the day's results. A rerun writes the same value;
a night that finds no match, or whose lap read fails, never clears a value saved before.

The command prints one day's lap layout (group types, lap counts, field names, and which laps last 5 minutes)
for every done run with a COROS activity, and saves a benchmark's result (unless `--dry-run`). It's how the layout
is checked against a real run, and how a day is saved again after a fix. COROS is only read, through the web login.

Health data: distances, heart rates and paces are never printed or logged, here or in errors.

Run from the repo root:  python -m backend.benchmark_results --date YYYY-MM-DD [--user-id ID] [--dry-run]
"""

import argparse
from datetime import date

from backend.account_logins import user_credentials
from backend.cli_errors import cli_failures, require_coros_credentials, resolve_user_id
from backend.coros_client import COROS_KM_LAP_CM, COROS_WHOLE_RUN_LAP_TYPE, CorosSession
from backend.db import Database, backend_name, connect
from backend.planned_workouts import parse_steps
from backend.secrets import get_secrets
from backend.workout_comparison import DayComparison

BENCHMARK_SESSION_TYPE = "benchmark"
BENCHMARK_EFFORT_S = 300  # the 5-minute effort
LAP_TOLERANCE_S = 2  # a watch lap closes a second or two either side of the step's end
EFFORT_STEP_NAME = "Steady run"  # how workout_steps names a steady run step

_SAVE_SQL = (
    "UPDATE workouts SET benchmark_distance_m = ?"
    " WHERE id = ? AND user_id = ? AND status = 'done' AND session_type = 'benchmark'"
)
_DAY_RUNS_SQL = (
    "SELECT id, title, session_type, steps_json, coros_activity_id FROM workouts"
    " WHERE user_id = ? AND scheduled_date = ? AND status = 'done' AND coros_activity_id IS NOT NULL"
    " ORDER BY created_at, id"
)


def _flat_steps(steps: list[dict]) -> list[dict]:
    """coros-mcp steps with every repeat written out, in the order the watch runs them."""
    flat = []
    for step in steps:
        flat += _flat_steps(step["steps"]) * step["repeat"] if "repeat" in step else [step]
    return flat


def _number(value) -> float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _lasts_5_minutes(lap: dict) -> bool:
    hundredths = _number(lap.get("time"))
    return hundredths is not None and abs(hundredths / 100 - BENCHMARK_EFFORT_S) <= LAP_TOLERANCE_S


def _step_groups(lap_groups: list[dict]) -> list[dict]:
    """Lap groups that may be per-step laps: not the whole run, not the 1 km auto-laps."""
    return [g for g in lap_groups
            if g.get("type") != COROS_WHOLE_RUN_LAP_TYPE and g.get("lapDistance") != COROS_KM_LAP_CM]


def _effort_index(steps_json) -> tuple[int, int] | None:
    """(the 5-minute steady step's place, the number of planned steps), or None unless exactly one such step."""
    parsed = parse_steps(steps_json)
    if parsed is None:
        return None
    flat = _flat_steps(parsed[0])
    efforts = [i for i, step in enumerate(flat)
               if step.get("name") == EFFORT_STEP_NAME and step.get("duration_minutes") == BENCHMARK_EFFORT_S / 60]
    return (efforts[0], len(flat)) if len(efforts) == 1 else None


def benchmark_distance_m(lap_groups: list[dict], steps_json) -> int | None:
    """The 5-minute effort's distance in whole metres, or None unless the laps match the planned steps exactly."""
    effort = _effort_index(steps_json)
    groups = _step_groups(lap_groups)
    if effort is None or len(groups) != 1:
        return None
    index, step_count = effort
    laps = groups[0].get("lapItemList") or []
    if len(laps) != step_count or not _lasts_5_minutes(laps[index]):
        return None
    centimetres = _number(laps[index].get("distance"))
    return round(centimetres / 100) if centimetres and centimetres > 0 else None


def describe_lap_shape(lap_groups: list[dict], steps_json=None) -> list[str]:
    """The lap layout as text lines: each group's type, kind of lap length, lap count, field names and which laps
    last 5 minutes, plus the planned step count. Never a distance, time, heart rate or pace."""
    lines = []
    for group in lap_groups:
        laps = group.get("lapItemList") or []
        lap_distance = group.get("lapDistance")
        # A whole-run group's lapDistance is the run's distance: only the known fixed values are printed.
        length = {COROS_KM_LAP_CM: "1 km", 0: "0"}.get(lap_distance, "other")
        keys = sorted({key for lap in laps for key in lap})
        lines.append(f"type={group.get('type')} lapDistance={length} laps={len(laps)} keys={','.join(keys)}")
        lines.append("  5 min: " + " ".join("yes" if _lasts_5_minutes(lap) else "no" for lap in laps))
    if steps_json is not None:
        parsed = parse_steps(steps_json)
        lines.append(f"planned steps: {len(_flat_steps(parsed[0])) if parsed else 'unreadable'}")
        effort = _effort_index(steps_json)
        lines.append(f"5-min steady step: {'step ' + str(effort[0] + 1) if effort else 'not exactly one'}")
    return lines


def _save_distance(database: Database, user_id: str, workout_id: str, distance_m: int | None,
                   dry_run: bool) -> str:
    """Save a found distance (a miss never clears an earlier one). Returns the status word to print."""
    if distance_m is None:
        return "no 5-minute lap"
    if dry_run:
        return "would save"
    database.execute(_SAVE_SQL, (distance_m, workout_id, user_id))
    return "saved"


def _read_benchmark(coros: CorosSession, activity: dict, steps_json,
                    describe: bool = False) -> tuple[list[str], int | None, str | None]:
    """Read a run's laps: (the layout lines when `describe`, the 5-minute distance when `steps_json` is given,
    None) or ([], None, the failure status). A failed read or a reply shaped unexpectedly gives the failure, by
    its type only: COROS text may hold lap data."""
    try:
        laps = coros.read_activity_laps(str(activity["activity_id"]), activity["sport_type"])
        lines = describe_lap_shape(laps, steps_json) if describe else []
        return lines, None if steps_json is None else benchmark_distance_m(laps, steps_json), None
    except Exception as error:  # never fails the night
        return [], None, f"not available ({type(error).__name__})"


def save_benchmark_results(database: Database, coros: CorosSession, user_id: str, planned: list[dict],
                           comparison: DayComparison, dry_run: bool = False) -> list[str]:
    """Save the 5-minute distance of each done benchmark in `comparison`. Returns one status per benchmark run."""
    benchmarks = {row["id"]: row for row in planned if row.get("session_type") == BENCHMARK_SESSION_TYPE}
    statuses = []
    for outcome in comparison.outcomes:
        row = benchmarks.get(outcome.workout_id)
        if row is None or outcome.activity is None:
            continue
        _, distance, failure = _read_benchmark(coros, outcome.activity, row["steps_json"])
        statuses.append(failure or _save_distance(database, user_id, row["id"], distance, dry_run))
    return statuses


def describe_and_save_day(database: Database, coros: CorosSession, user_id: str, day: date,
                          dry_run: bool = False) -> None:
    """Print the lap layout of each done run on `day`, and save each benchmark's result unless `dry_run`."""
    runs = database.execute(_DAY_RUNS_SQL, (user_id, day.isoformat()))
    if not runs:
        print("no done runs with a COROS activity on that date")
        return
    activities = {str(a["activity_id"]): a for a in coros.list_activities(day)}
    for run in runs:
        print(f"run: {run['title']}")
        activity = activities.get(str(run["coros_activity_id"]))
        if activity is None:
            print("not on COROS for that date: nothing saved")
            continue
        benchmark = run["session_type"] == BENCHMARK_SESSION_TYPE
        lines, distance, failure = _read_benchmark(coros, activity, run["steps_json"] if benchmark else None,
                                                   describe=True)
        if failure:
            print(f"laps: {failure}")
            continue
        for line in lines:
            print(line)
        if not benchmark:
            print("not a benchmark: nothing saved")
            continue
        print(f"benchmark: {_save_distance(database, user_id, run['id'], distance, dry_run)}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Show a day's lap layout and save its benchmark result.")
    parser.add_argument("--date", required=True, type=date.fromisoformat, help="the run's date, YYYY-MM-DD")
    parser.add_argument("--user-id", help="whose runs (default: the only user)")
    parser.add_argument("--dry-run", action="store_true", help="print the layout; save nothing")
    args = parser.parse_args(argv)
    with cli_failures(prefix="benchmark_results: ") as stage:
        secrets = get_secrets()
        database = connect(secrets)
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, args.user_id)
        creds = user_credentials(database, secrets, user_id)
        require_coros_credentials(creds)
        stage.name = "COROS read"
        describe_and_save_day(database, CorosSession(creds), user_id, args.date, dry_run=args.dry_run)


if __name__ == "__main__":
    main()
