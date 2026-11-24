"""Preview a new multi-week plan from Claude for a fixed example goal. Read-only: no database, no COROS.

Run from the repo root:
    PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_generation [run_days strength_days]

The split defaults to 4 run days and no strength.

Cost: each run is one paid Claude call (Opus, likely under $1), two if the first reply fails the checks. The prompts are
`backend/prompts/coaching_rules.md` + `backend/prompts/plan_generation.md`.
"""

import math
import sys
from datetime import date, datetime, timedelta

from backend.cli_errors import fail
from backend.coros_client import MELBOURNE
from backend.secrets import fill_from_env, get_secrets
from backend.weekly_split import WeeklySplitError, check_weekly_split
from backend.workout_planners.claude import ask_claude


def weeks_between(start: date, target: date) -> int:
    """Weeks from `start` to `target`, both days included; a part week counts as a week."""
    return math.ceil(((target - start).days + 1) / 7)


def example_goal(today: date, run_days: int = 4, strength_days: int = 0) -> dict:
    """Run 5K continuously: 10 weeks from next Monday, 4 run days and no strength unless given.
    Raises WeeklySplitError for a split that can't work."""
    split = check_weekly_split(run_days, strength_days)
    start = today + timedelta(days=7 - today.weekday())
    target = start + timedelta(weeks=10, days=-1)
    return {
        "goal_type": "5k", "start_date": start.isoformat(), "target_date": target.isoformat(),
        "weeks_total": weeks_between(start, target), "run_days": split.run_days,
        "strength_days": split.strength_days, "ability": "getting-back", "runs_per_week_now": 2, "injuries": [],
    }


def generate_plan(creds: dict, goal: dict, client=None) -> dict:
    """Ask the planner for a new plan. Never raises for a failed call.

    Returns {ok, status, error_type?, usage, duration_ms, plan?}.
    """
    return ask_claude(creds, lambda planner: planner.generate_plan(goal), client)


def format_workout_lines(workout: dict) -> list[str]:
    """A workout's line (weekday, date, type, minutes, HR target, title) and its WHY TODAY line."""
    weekday = date.fromisoformat(workout["date"]).strftime("%a")
    return [
        f"  {weekday} {workout['date'][5:]}  {workout.get('session_type', ''):<14}"
        f"{workout.get('duration_min', ''):>4} min  {workout.get('hr_target') or '-':<20}{workout.get('title')}"
        + (" ★ benchmark" if workout.get("session_type") == "benchmark" else ""),
        f"      why: {workout.get('why_today')}",
    ]


def format_failure(label: str, result: dict) -> str:
    """A failed result's line (e.g. "No plan: status=..."), then any problems its reply failed."""
    return "\n".join([f"{label}: status={result.get('status')} error_type={result.get('error_type')}"]
                     + [f"  - {problem}" for problem in result.get("problems", [])])


def format_plan(result: dict) -> str:
    if not result.get("ok"):
        return format_failure("No plan", result)
    plan = result["plan"]
    lines = []
    for week in plan.get("weeks", []):
        lines += ["", f"Week {week.get('week')} · {week.get('phase')}{' · deload' if week.get('deload') else ''}"
                      f" · {week.get('weekly_run_min')} run min · {week.get('focus')}"]
        for workout in plan.get("workouts", []):
            if workout.get("week") != week.get("week"):
                continue
            lines += format_workout_lines(workout)
    lines += ["", f"Why: {plan.get('rationale')}"]
    usage = result.get("usage") or {}
    lines.append(
        f"(tokens in/out: {usage.get('input_tokens')}/{usage.get('output_tokens')}; "
        f"took {result.get('duration_ms')} ms. Nothing was saved.)"
    )
    return "\n".join(lines)


def _split_args(argv: list[str]) -> tuple[int, int]:
    if not argv:
        return 4, 0
    if len(argv) != 2:
        fail("usage: python -m backend.plan_generation [run_days strength_days]")
    try:
        return int(argv[0]), int(argv[1])
    except ValueError:
        fail("run_days and strength_days must be whole numbers")


def main(argv: list[str] | None = None) -> int:
    run_days, strength_days = _split_args(argv or [])
    try:
        goal = example_goal(datetime.now(MELBOURNE).date(), run_days, strength_days)
    except WeeklySplitError as error:  # its text holds only numbers
        fail(str(error))
    creds = fill_from_env(get_secrets(), ("CLAUDE_API_KEY",))
    print(f"Goal: {goal['goal_type']}, {goal['start_date']} to {goal['target_date']} ({goal['weeks_total']} weeks)")
    result = generate_plan(creds, goal)
    print(format_plan(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
