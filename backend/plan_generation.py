"""Preview a new multi-week plan from Claude for a fixed example goal. Read-only: no database, no COROS.

Run from the repo root:
    PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_generation

Cost: each run is one paid Claude call (Opus, likely under $1). The prompts are
`backend/prompts/coaching_rules.md` + `backend/prompts/plan_generation.md`.
"""

import math
import sys
import time
from datetime import date, datetime, timedelta

from backend.coros_client import MELBOURNE
from backend.secrets import fill_from_env, get_secrets
from backend.weekly_split import check_weekly_split
from backend.workout_planners.claude import ClaudePlanner, make_client


def weeks_between(start: date, target: date) -> int:
    """Weeks from `start` to `target`, both days included; a part week counts as a week."""
    return math.ceil(((target - start).days + 1) / 7)


def example_goal(today: date) -> dict:
    """Run 5K continuously: 10 weeks from next Monday, 4 run days and no strength."""
    split = check_weekly_split(4, 0)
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
    started = time.monotonic()
    try:
        planner = ClaudePlanner(client if client is not None else make_client(creds["CLAUDE_API_KEY"]))
        result = planner.generate_plan(goal)
    except Exception as error:  # e.g. a missing key or SDK
        result = {"ok": False, "status": "api_error", "error_type": type(error).__name__, "usage": {}}
    result["duration_ms"] = int((time.monotonic() - started) * 1000)
    return result


def format_plan(result: dict) -> str:
    if not result.get("ok"):
        return f"No plan: status={result.get('status')} error_type={result.get('error_type')}"
    plan = result["plan"]
    lines = []
    for week in plan.get("weeks", []):
        lines += ["", f"Week {week.get('week')} · {week.get('phase')}{' · deload' if week.get('deload') else ''}"
                      f" · {week.get('weekly_run_min')} run min · {week.get('focus')}"]
        for workout in plan.get("workouts", []):
            if workout.get("week") != week.get("week"):
                continue
            weekday = date.fromisoformat(workout["date"]).strftime("%a")
            lines.append(
                f"  {weekday} {workout['date'][5:]}  {workout.get('session_type', ''):<14}"
                f"{workout.get('duration_min', ''):>4} min  {workout.get('hr_target') or '-':<20}{workout.get('title')}"
                + (" ★ benchmark" if workout.get("session_type") == "benchmark" else "")
            )
            lines.append(f"      why: {workout.get('why_today')}")
    lines += ["", f"Why: {plan.get('rationale')}"]
    usage = result.get("usage") or {}
    lines.append(
        f"(tokens in/out: {usage.get('input_tokens')}/{usage.get('output_tokens')}; "
        f"took {result.get('duration_ms')} ms. Nothing was saved.)"
    )
    return "\n".join(lines)


def main() -> int:
    creds = fill_from_env(get_secrets(), ("CLAUDE_API_KEY",))
    goal = example_goal(datetime.now(MELBOURNE).date())
    print(f"Goal: {goal['goal_type']}, {goal['start_date']} to {goal['target_date']} ({goal['weeks_total']} weeks)")
    result = generate_plan(creds, goal)
    print(format_plan(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
