"""Make a new multi-week plan from Claude for the goal in `backend/config.yaml` (copy `config.example.yaml`).

Run from the repo root (`--dry-run` prints the plan and writes nothing: no database, no COROS):
    PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_generation --dry-run

The settings file holds age and health conditions: they go to Claude only, and are never printed or logged.

Cost: each run is one paid Claude call (Opus, likely under $1), two if the first reply fails the checks. The prompts are
`backend/prompts/coaching_rules.md` + `backend/prompts/plan_generation.md`.
"""

import argparse
import math
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

from backend.cli_errors import CliError, cli_failures
from backend.coros_client import MELBOURNE
from backend.secrets import fill_from_env, get_secrets
from backend.weekly_split import WeeklySplitError, check_weekly_split
from backend.workout_planners.claude import ask_claude


def weeks_between(start: date, target: date) -> int:
    """Weeks from `start` to `target`, both days included; a part week counts as a week."""
    return math.ceil(((target - start).days + 1) / 7)


CONFIG_PATH = Path(__file__).resolve().parent / "config.yaml"
DEFAULT_WEEKS = {"5k": 10, "10k": 12, "habit": 8}  # plan length when no target date is set
MAX_WEEKS = 26
BACKGROUNDS = ("getting-back", "new", "occasional")


class PlanInputsError(ValueError):
    """Settings that can't make a plan. The message names fields and allowed values, never a setting's value."""


def load_plan_inputs(path: Path) -> dict:
    """The settings file as a dict. Raises PlanInputsError if it's missing or isn't a YAML mapping."""
    try:
        inputs = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise PlanInputsError(f"no settings file at {path}: copy backend/config.example.yaml") from None
    except yaml.YAMLError:  # its text quotes the file, which holds health data
        raise PlanInputsError(f"settings file {path} isn't valid YAML") from None
    if not isinstance(inputs, dict):
        raise PlanInputsError(f"settings file {path} must hold one setting per line, e.g. goal: 5k")
    return inputs


def _is_whole(value, low: int, high: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and low <= value <= high


def _is_text_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _target_date(value, start: date, goal_type: str) -> date:
    if value is None:
        return start + timedelta(weeks=DEFAULT_WEEKS[goal_type], days=-1)
    try:
        target = date.fromisoformat(value) if isinstance(value, str) else date(value.year, value.month, value.day)
    except (AttributeError, TypeError, ValueError):
        raise PlanInputsError("target_date must be a date like 2027-02-28, or blank") from None
    if target < start or weeks_between(start, target) > MAX_WEEKS:
        raise PlanInputsError(f"target_date must be from {start.isoformat()} and at most {MAX_WEEKS} weeks on")
    return target


def goal_from_inputs(inputs: dict, today: date) -> dict:
    """The planner's goal from the settings: next Monday to the target date (or the goal's default length)."""
    goal_type = inputs.get("goal")
    if goal_type not in DEFAULT_WEEKS:
        raise PlanInputsError(f"goal must be one of {', '.join(DEFAULT_WEEKS)}")
    try:
        split = check_weekly_split(inputs.get("run_days"), inputs.get("strength_days", 0))
    except WeeklySplitError as error:
        raise PlanInputsError(str(error)) from None
    if split.strength_days > 0:
        raise PlanInputsError("strength_days must be 0: strength days wait for ADR-007")
    if inputs.get("running_background") not in BACKGROUNDS:
        raise PlanInputsError(f"running_background must be one of {', '.join(BACKGROUNDS)}")
    if not _is_whole(inputs.get("runs_per_week_now"), 0, 7):
        raise PlanInputsError("runs_per_week_now must be a whole number from 0 to 7")
    for field in ("injuries", "health_conditions"):
        if not _is_text_list(inputs.get(field, [])):
            raise PlanInputsError(f"{field} must be a list, e.g. [] or [left knee]")
    age = inputs.get("age")
    if age is not None and not _is_whole(age, 10, 100):
        raise PlanInputsError("age must be blank or a whole number from 10 to 100")

    start = today + timedelta(days=7 - today.weekday())
    target = _target_date(inputs.get("target_date"), start, goal_type)
    return {
        "goal_type": goal_type, "start_date": start.isoformat(), "target_date": target.isoformat(),
        "weeks_total": weeks_between(start, target), "run_days": split.run_days,
        "strength_days": split.strength_days, "ability": inputs["running_background"],
        "runs_per_week_now": inputs["runs_per_week_now"], "injuries": inputs.get("injuries", []),
        "age": age, "health_conditions": inputs.get("health_conditions", []),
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
        f"took {result.get('duration_ms')} ms)"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.plan_generation", description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the plan; write nothing")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH, help="the settings file (default: %(default)s)")
    args = parser.parse_args(argv)
    with cli_failures((PlanInputsError,)):
        if not args.dry_run:  # saving and the COROS write come next; until then refuse before any paid call
            raise CliError("saving a plan isn't built yet: pass --dry-run")
        goal = goal_from_inputs(load_plan_inputs(args.config), datetime.now(MELBOURNE).date())
        print(f"Goal: {goal['goal_type']}, {goal['start_date']} to {goal['target_date']} ({goal['weeks_total']} weeks)")
        result = generate_plan(fill_from_env(get_secrets(), ("CLAUDE_API_KEY",)), goal)
        print(format_plan(result))
        if not result["ok"]:
            return 1
        print("Dry run: nothing was saved.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
