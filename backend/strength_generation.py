"""The strength coach: one GM2 strength session (legs, or upper body and core) from her saved shortlist,
checked in plain code (`plan_validation.check_strength_workout`, one retry) and given in speediance-cli's plan
format. The coach sees her recovery and cycle summaries only (never values or dates); none of it is printed, and
neither is the coach's rationale (it could quote them): the command prints the workout only.

Run from the repo root to print a sample for review (nothing is saved or sent to the machine):

    python -m backend.strength_generation --focus legs|upper_core [--minutes 20|30|45] [--goal running|tone]
        [--ease-off] [--user-id ID] [--speediance-dry-run]

`--minutes` is the session's length (default 30); the checks refuse a workout that doesn't fit it.

Cost: one paid Claude call, two when the first reply fails the checks. `--speediance-dry-run` passes the
workout through `speediance-cli push --dry-run`, which checks the format without creating a workout.
"""

import argparse
import sys
from datetime import date, datetime
from itertools import groupby

from backend.account_logins import user_credentials
from backend.cli_errors import cli_failures, resolve_user_id
from backend.coach_calls import CLIENT_TIMEOUT_S, ask_coach
from backend.coros_client import CADENCE_WORKOUT_PREFIX, MELBOURNE
from backend.db import Database, backend_name, connect
from backend.exercise_catalog import format_catalog_for_prompt, read_exercise_catalog
from backend.menstrual_cycle import read_period_starts, summarise_cycle
from backend.plan_validation import STRENGTH_SESSION_ESTIMATE, TONE_SETS_PER_MUSCLE
from backend.recovery_signals import read_recovery_summary
from backend.secrets import get_secrets
from backend.speediance_client import SpeedianceCliError, push_plan
from backend.strength_progression import exercise_ceilings_kg
from backend.weekly_split import (
    DEFAULT_STRENGTH_GOAL, DEFAULT_STRENGTH_SESSION_MINUTES, STRENGTH_GOALS, STRENGTH_SESSION_MINUTES,
)
from backend.workout_planner import STRENGTH_FOCUSES, format_failure

# Each attachment's cautious default, and its ceiling for an exercise she hasn't done yet; for one she has, the
# ceiling is what she lifted plus one step (`strength_progression.exercise_ceilings_kg`).
STARTING_WEIGHTS_KG = {"barbell": 10, "dual_handles": 5, "single_handle": 3, "tricep_rope": 5, "bodyweight": 0}


class EmptyShortlistError(ValueError):
    """No saved shortlist: the coach would have nothing to choose from."""


def build_strength_request(database: Database, user_id: str, focus: str, today: date, ease_off: bool = False,
                           for_whole_plan: bool = False,
                           session_minutes: int = DEFAULT_STRENGTH_SESSION_MINUTES,
                           strength_goal: str = DEFAULT_STRENGTH_GOAL) -> dict:
    """What the strength coach and the checks need. `exercises_by_id` is for the checks only; the session must fit
    `session_minutes` (the length she picked for the plan). `exercise_ceilings_kg`: the most for each exercise she has
    done (else her attachment's starting weight). `strength_goal` tone caps the sets a muscle
    (`max_sets_per_muscle`; null: no cap).
    The session is eased when asked, on a legs day (always light), on poor recovery or in her cycle's easy window.
    A plan's standing workout
    (`for_whole_plan`) ignores today's recovery and cycle: one bad day mustn't ease every strength day of the plan."""
    rows = read_exercise_catalog(database, user_id)
    if not rows:
        raise EmptyShortlistError("no exercise shortlist saved; run python -m backend.exercise_catalog first")
    recovery = cycle = None
    if not for_whole_plan:
        recovery = read_recovery_summary(database, user_id, today)
        cycle = summarise_cycle(read_period_starts(database, user_id), today)
    return {
        "focus": focus,
        "catalog": format_catalog_for_prompt(rows),
        "exercises_by_id": {row["exercise_id"]: row for row in rows},
        "starting_weights_kg": dict(STARTING_WEIGHTS_KG),
        "exercise_ceilings_kg": exercise_ceilings_kg(database, user_id),
        "recovery": recovery,
        "cycle": cycle,
        # A leg day may sit beside an easy run (`plan_validation.run_allowed_beside_leg_day`), so it's always light.
        "ease_off": bool(ease_off or focus == "legs" or (recovery and recovery["poor"])
                         or (cycle and "easy_days" in cycle)),
        "session_minutes": session_minutes,
        "session_estimate": dict(STRENGTH_SESSION_ESTIMATE),
        "strength_goal": strength_goal,
        "max_sets_per_muscle": TONE_SETS_PER_MUSCLE if strength_goal == "tone" else None,
    }


def generate_strength_workout(creds: dict, request: dict, client=None, budget_s: float = CLIENT_TIMEOUT_S) -> dict:
    """Ask the coach, waiting at most `budget_s` for the call and its retry.
    Returns {ok, status, workout?, error_type?, problems?, usage, duration_ms}; never raises."""
    return ask_coach(creds, lambda planner: planner.generate_strength_workout(request, budget_s), client)


def to_speediance_plan(workout: dict) -> dict:
    """The checked workout in speediance-cli's plan format (`speediance_client.push_plan`)."""
    return {"name": CADENCE_WORKOUT_PREFIX + workout["title"], "exercises": workout["exercises"]}


def format_strength_workout(plan: dict) -> str:
    """The plan as lines: its name, then each exercise's sets (`3 × 10 @ 8 kg, rest 90 s`)."""
    lines = [plan["name"]]
    for exercise in plan["exercises"]:
        groups = [f"{len(list(same))} × {reps} @ {weight:g} kg, rest {rest} s"
                  for (reps, weight, rest), same in groupby(exercise["sets"],
                                                            lambda s: (s["reps"], s["weight"], s["rest"]))]
        lines.append(f"  {exercise['id']} {exercise['title']}: {'; '.join(groups)}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Print a sample GM2 strength workout from the coach (paid call).")
    parser.add_argument("--focus", choices=STRENGTH_FOCUSES, required=True)
    parser.add_argument("--ease-off", action="store_true", help="ease the session off whatever her data says")
    parser.add_argument("--minutes", type=int, choices=STRENGTH_SESSION_MINUTES,
                        default=DEFAULT_STRENGTH_SESSION_MINUTES, help="the session's length")
    parser.add_argument("--goal", choices=STRENGTH_GOALS, default=DEFAULT_STRENGTH_GOAL, help="her strength goal")
    parser.add_argument("--user-id", help="whose shortlist (default: the only user)")
    parser.add_argument("--speediance-dry-run", action="store_true",
                        help="also pass it through speediance-cli's dry run (creates nothing)")
    args = parser.parse_args(argv)
    safe_errors = (EmptyShortlistError, SpeedianceCliError)
    with cli_failures(safe_errors=safe_errors, prefix="strength_generation: ") as stage:
        secrets = get_secrets()
        database = connect(secrets)
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, args.user_id)
        request = build_strength_request(database, user_id, args.focus, datetime.now(MELBOURNE).date(),
                                         args.ease_off, session_minutes=args.minutes, strength_goal=args.goal)
        stage.name = "Claude"
        result = generate_strength_workout(secrets, request)
        if not result["ok"]:
            print(format_failure("No strength workout", result))
            sys.exit(1)
        plan = to_speediance_plan(result["workout"])
        print(format_strength_workout(plan))
        if args.speediance_dry_run:
            stage.name = "Speediance dry run"
            # its reply holds her user id: never printed
            push_plan(user_credentials(database, secrets, user_id), plan, dry_run=True)
            print("accepted by speediance-cli dry run")


if __name__ == "__main__":
    main()
