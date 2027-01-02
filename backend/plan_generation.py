"""Make a new multi-week plan from Claude for the goal in `backend/config.yaml` (copy `config.example.yaml`).

Run from the repo root (`--dry-run` prints the plan and writes nothing: no database, no COROS, so no person's
heart-rate values either: the coach writes effort targets):
    PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_generation --dry-run

A dry run can try another coach for that run only, leaving the task table (`workout_planners.COACH_TASKS`) as it is:
`--provider NAME --model MODEL`, or `--model MODEL` alone for the table's provider.

Without `--dry-run` the checked plan, its runs and its strength days are saved in one go. Then the calendar sync puts
tomorrow plus 6 days on COROS (the nightly check adds the rest night by night). Last, the strength coach writes one
GM2 workout per focus the plan uses (legs, full body, upper body/core), stored on each strength day of that focus; a failed
strength call leaves those days without exercises and doesn't fail the plan. It refuses before asking Claude when a plan
already exists (active or paused) or an old plan still has planned runs.

`--strength-only` asks the strength coach again only for the current plan's planned strength days still without
exercises (days added in the app too; a focus that already has a workout is copied, not asked) (exit 1 while any
focus still fails); it never touches the plan, its runs or COROS.

The app starts the same steps from its onboarding answers (`goal_from_onboarding`), run in a background Lambda by
`run_generation`, which records each step on a `plan_generation_runs` row. After she changes her plan's strength days
in the app (`strength_schedule`), the same Lambda runs `fill_strength_days` to write the new days' exercises.

The settings file holds age and health conditions: they go to Claude only, and are never printed or logged.

Cost: each run is one paid Claude call (Opus, likely under $1), two if the first reply fails the checks, plus one
strength call per focus the plan uses (two each on a retry). The prompts are
`backend/prompts/coaching_rules.md` + `backend/prompts/plan_generation.md`.
"""

import argparse
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
import math
import sqlite3
import sys
import time
import uuid
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

from backend import plan_generation_runs, workout_planners
from backend.account_logins import user_credentials
from backend.calendar_sync import sync_calendar
from backend.cli_errors import cli_failures, resolve_user_id
from backend.coach_calls import CLIENT_TIMEOUT_S, MIN_RETRY_S, ask_coach, call_line, describe_call
from backend.coros_client import MELBOURNE, CorosSession
from backend.db import Database, TursoSqlError, backend_name, connect
from backend.goal_run import goal_run_targets, read_easy_min_per_km
from backend.plan_cleanup import retire_or_remove_statements
from backend.plan_pause import BUILD_ALLOWANCE, earliest_change_day
from backend.plan_validation import (
    DEFAULT_PROGRESSION, PROGRESSIONS, RULE_REACH_DAYS, RUN_CAP_MIN_RANGE, goal_first_day, strength_rule_item,
    valid_run_cap,
)
from backend.planned_workouts import (
    RUNS_TABLE, fail_batch_unless_exists, finish_past_plan, plan_week_upsert, planner_workout_insert,
    read_current_plan, read_day_added_walks,
)
from backend.secrets import fill_from_env, get_secrets
from backend.strength_progression import try_strength_progression
from backend.strength_days import (
    STRENGTH_SQL, copy_workouts_statement, needs_workout_where, plan_goal_sql,
    store_workout_statement, strength_day_insert, strength_kind_sql, strength_sql,
)
from backend.weekly_split import (
    DEFAULT_STRENGTH_GOAL, DEFAULT_STRENGTH_SESSION_MINUTES, STRENGTH_GOALS, STRENGTH_SESSION_MINUTES,
    WeeklySplitError, check_weekly_split, first_week_split, is_session_minutes, plan_monday,
)
from backend.workout_comparison import compare_day
from backend.workout_planner import format_failure
from backend.workout_steps import heart_rate_bands, read_heart_rate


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


def _as_date(value) -> date:
    """A YYYY-MM-DD text or a date (YAML reads an unquoted date as one). Raises ValueError/TypeError/AttributeError."""
    return date.fromisoformat(value) if isinstance(value, str) else date(value.year, value.month, value.day)


def _target_date(value, start: date, first: date, goal_type: str) -> date:
    """Her goal date: from her first day `first`, at most MAX_WEEKS weeks from week 1's Monday `start`; without one,
    the goal's default length from `start`."""
    if value is None:
        return start + timedelta(weeks=DEFAULT_WEEKS[goal_type], days=-1)
    try:
        target = _as_date(value)
    except (AttributeError, TypeError, ValueError):
        raise PlanInputsError("target_date must be a date like 2027-02-28, or blank") from None
    if target < first or weeks_between(start, target) > MAX_WEEKS:
        raise PlanInputsError(f"target_date must be from {first.isoformat()} and at most {MAX_WEEKS} weeks on")
    return target


MAX_START_DAYS_AHEAD = 27  # the latest start she can pick: 4 weeks of days, the earliest included


def start_range(today: date, now: datetime) -> tuple[date, date]:
    """(the earliest, the latest) day a new plan can start: `earliest_change_day` an hour from `now` (the 22:00
    nightly check sends only tomorrow's GM2 workout and tonight's ran before the build wrote it), up to
    MAX_START_DAYS_AHEAD days after it."""
    earliest = earliest_change_day(now + BUILD_ALLOWANCE, today)
    return earliest, earliest + timedelta(days=MAX_START_DAYS_AHEAD)


def plan_first_day(today: date, now: datetime, chosen=None) -> date:
    """The day a new plan starts. Her chosen day (`chosen`, a date or YYYY-MM-DD) moved up to `start_range`'s earliest
    when it's become too early (never a failed build); past the latest, or not a date, is a PlanInputsError. Without
    one (older apps, a blank setting), the first Monday on or after the earliest day: so a build from 21:00 Sunday
    Melbourne starts the Monday after next."""
    earliest, latest = start_range(today, now)
    if chosen is None:
        return earliest + timedelta(days=-earliest.weekday() % 7)
    try:
        day = _as_date(chosen)
    except (AttributeError, TypeError, ValueError):
        raise PlanInputsError("start_date must be a date like 2027-02-01, or blank") from None
    if day > latest:
        raise PlanInputsError(f"start_date must be at most {MAX_START_DAYS_AHEAD} days after {earliest.isoformat()}")
    return max(day, earliest)


def _choice(inputs: dict, key: str, choices: tuple[str, ...], default: str) -> str:
    """The `key` setting, or `default` when it's left out or blank; PlanInputsError when it isn't one of `choices`."""
    value = inputs.get(key)
    if value is None:
        return default
    if value not in choices:
        raise PlanInputsError(f"{key} must be one of {', '.join(choices)}")
    return value


def goal_from_inputs(inputs: dict, today: date, now: datetime) -> dict:
    """The planner's goal from the settings: from `plan_first_day` (her `start_date` setting, else the first Monday) to
    the target date (or the goal's default length). `start_date` is week 1's Monday and `first_day` her first day; a
    short week 1 gets `first_week_split`. `today` is her local date and `now` the aware time."""
    goal_type = inputs.get("goal")
    if goal_type not in DEFAULT_WEEKS:
        raise PlanInputsError(f"goal must be one of {', '.join(DEFAULT_WEEKS)}")
    try:
        split = check_weekly_split(inputs.get("run_days"), inputs.get("strength_days", 0))
    except WeeklySplitError as error:
        raise PlanInputsError(str(error)) from None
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
    session_minutes = inputs.get("strength_session_minutes")
    if session_minutes is None:  # left out or blank
        session_minutes = DEFAULT_STRENGTH_SESSION_MINUTES
    elif not is_session_minutes(session_minutes):
        raise PlanInputsError(
            f"strength_session_minutes must be one of {', '.join(map(str, STRENGTH_SESSION_MINUTES))}")
    strength_goal = _choice(inputs, "strength_goal", STRENGTH_GOALS, DEFAULT_STRENGTH_GOAL)
    progression = _choice(inputs, "progression", PROGRESSIONS, DEFAULT_PROGRESSION)
    max_run_min = inputs.get("max_run_min")
    if max_run_min is not None and not valid_run_cap(max_run_min):
        raise PlanInputsError("max_run_min must be blank or a whole number from {} to {}".format(*RUN_CAP_MIN_RANGE))

    first = plan_first_day(today, now, inputs.get("start_date"))
    start = plan_monday(first)
    target = _target_date(inputs.get("target_date"), start, first, goal_type)
    return {
        "goal_type": goal_type, "start_date": start.isoformat(), "first_day": first.isoformat(),
        "first_week_split": asdict(first_week_split(split, first)),
        "target_date": target.isoformat(),
        "weeks_total": weeks_between(start, target), "run_days": split.run_days,
        "strength_days": split.strength_days, "ability": inputs["running_background"],
        "runs_per_week_now": inputs["runs_per_week_now"], "injuries": inputs.get("injuries", []),
        "age": age, "health_conditions": inputs.get("health_conditions", []),
        "strength_session_minutes": session_minutes, "strength_goal": strength_goal,
        "progression": progression, "max_run_min": max_run_min,
    }


ONBOARDING_INJURIES = ("knee", "shin", "ankle", "hip")  # the app's choices; its "none" means []


def goal_from_onboarding(body, today: date, now: datetime) -> dict:
    """The planner's goal from the app's onboarding answers. Raises PlanInputsError (fixed text) when they can't.

    Her start day (`goal.startDate`, YYYY-MM-DD, `plan_first_day`) is optional: without one the plan starts on the
    first Monday it can. Her goal date (`goal.targetDate`, YYYY-MM-DD, up to MAX_WEEKS out) is optional: without one the plan runs the
    goal's default length. The app sends no health conditions. An app that sends no progression or run cap (`goal.progression`, `goal.maxRunMin`) gets balanced with no cap.
    """
    sections = [body.get(name) if isinstance(body, dict) else None for name in ("profile", "background", "goal")]
    if not all(isinstance(section, dict) for section in sections):
        raise PlanInputsError("profile, background and goal must be objects")
    profile, background, goal = sections
    injuries = background.get("injuries", [])
    if not _is_text_list(injuries):
        raise PlanInputsError("injuries must be a list")
    return goal_from_inputs({
        "goal": goal.get("type"), "start_date": goal.get("startDate"), "target_date": goal.get("targetDate"),
        "run_days": goal.get("runDays"),
        "strength_days": goal.get("strengthDays", 0), "running_background": background.get("ability"),
        "runs_per_week_now": background.get("runsPerWeekNow"),
        "injuries": [injury for injury in injuries if injury in ONBOARDING_INJURIES],
        "age": profile.get("age"), "health_conditions": [],
        "strength_session_minutes": goal.get("strengthSessionMinutes"),
        "strength_goal": goal.get("strengthGoal"),
        "progression": goal.get("progression"), "max_run_min": goal.get("maxRunMin"),
    }, today, now)


class PlanGenerationError(ValueError):
    """A fixed message: the plan can't be saved, so nothing was asked or saved."""


class PlanChangedError(PlanGenerationError):
    """The plan a build replaces is no longer her current plan as it was when the build started."""


# `check_no_current_plan`'s `allowed` for the app's replace request: whichever plan is current at the check.
ANY_CURRENT_PLAN = "any current plan"


def _current_plan_key(database: Database, user_id: str) -> dict | None:
    """Her current plan's {id, status} (what a replace build stores and checks against), or None."""
    current = read_current_plan(database, user_id)
    return {"id": current["id"], "status": current["status"]} if current else None


def _raise_if_plan_changed(current: dict | None, replaces: dict) -> None:
    """PlanChangedError unless `current` ({id, status} now) is still the plan `replaces` names, with its status."""
    if current != replaces:
        raise PlanChangedError("the current plan changed while building; nothing was saved")


def check_no_current_plan(database: Database, user_id: str, first_day: str, today: date,
                          allowed: dict | str | None = None) -> dict | None:
    """Refuse before the paid call when saving would clash with a plan already in the database. An active plan that's
    over (`finish_past_plan`) is marked finished first, so it doesn't block her next goal.

    `allowed` lets one current plan through, for a build that replaces it: ANY_CURRENT_PLAN (the app asked to replace
    her plan), or the {id, status} the build stored at its start, only while still current with that status (else
    PlanChangedError). Returns the current plan's {id, status}, or None when there's none (a normal build, also when
    the plan to replace has since finished)."""
    finish_past_plan(database, user_id, today)
    current = _current_plan_key(database, user_id)
    if current is not None:
        if allowed is None:
            raise PlanGenerationError("a plan already exists (active or paused); nothing was asked or saved")
        if allowed != ANY_CURRENT_PLAN:
            _raise_if_plan_changed(current, allowed)
    # A plan finished or replaced by hand can leave planned runs; the one-run-a-day index would fail the save.
    if database.execute(
        f"SELECT w.id FROM {RUNS_TABLE} w JOIN plans p ON p.id = w.plan_id WHERE w.user_id = ? AND w.status = 'planned'"
        " AND p.status NOT IN ('active', 'paused') AND w.scheduled_date >= ? LIMIT 1", (user_id, first_day),
    ):
        raise PlanGenerationError("an old plan still has planned runs; nothing was asked or saved")
    # Likewise its planned strength days: the one-strength-day-a-day index would fail the save.
    if database.execute(
        f"SELECT s.id FROM workouts s JOIN plans p ON p.id = s.plan_id WHERE {strength_sql('s')} AND s.user_id = ?"
        " AND s.status = 'planned' AND p.status NOT IN ('active', 'paused') AND s.scheduled_date >= ? LIMIT 1",
        (user_id, first_day),
    ):
        raise PlanGenerationError("an old plan still has planned strength days; nothing was asked or saved")
    return current


def read_held_before_start(database: Database, user_id: str, first_day: str, today: date,
                           coros: CorosSession) -> list[dict]:
    """Her run days in the RULE_REACH_DAYS before the plan's `first_day` (done runs from any plan or none, and runs she added)
    and her done strength day the day before, as `{date, session_type[, title]}`: a new plan's first days can't make
    three run days in a row with them or put a run next to that leg day. Read at build time: no plan is current.

    When today is one of those days, today's COROS runs count too (any run, Cadence entry or not): tonight's 22:00
    check saves them, so until then only COROS knows them. A failed read adds none and prints one line: a COROS blip
    mustn't fail the build (her saved days still hold the rules)."""
    start = date.fromisoformat(first_day)
    runs = database.execute(
        f"SELECT scheduled_date AS date, COALESCE(session_type, type) AS session_type FROM {RUNS_TABLE}"
        " WHERE user_id = ? AND scheduled_date BETWEEN ? AND ?"
        " AND (status = 'completed' OR (status = 'planned' AND plan_id IS NULL))"
        " ORDER BY scheduled_date",
        (user_id, (start - timedelta(days=RULE_REACH_DAYS)).isoformat(), (start - timedelta(days=1)).isoformat()))
    strength = [strength_rule_item(row["date"], row["title"], row["steps_json"]) for row in database.execute(
        f"SELECT scheduled_date AS date, title, steps_json FROM workouts WHERE {STRENGTH_SQL}"
        " AND user_id = ? AND scheduled_date = ? AND status = 'completed'",
        (user_id, (start - timedelta(days=1)).isoformat()))]
    if start - timedelta(days=RULE_REACH_DAYS) <= today < start:
        try:
            # Run sport types only, and not the activity linked to a walk she added (it goes as a run workout).
            walks = read_day_added_walks(database, user_id, today.isoformat())
            linked = coros.list_linked_activity_ids(today) if walks else {}
            ran_today = bool(compare_day(walks, coros.list_activities(today), linked).unplanned_runs)
        except Exception as error:  # the type only: a message could hold account details
            print(f"today's COROS runs unread ({type(error).__name__}); the plan is held to her saved days only",
                  file=sys.stderr)
            ran_today = False
        if ran_today and today.isoformat() not in {run["date"] for run in runs}:
            runs.append({"date": today.isoformat(), "session_type": "run"})
    return runs + strength


def save_plan(database: Database, user_id: str, goal: dict, plan: dict, now: datetime,
              replaces: dict | None = None) -> tuple[str, int, int]:
    """Save a checked plan, its weeks, its runs and its strength days in one transaction.
    Returns (plan id, runs saved, strength days saved).

    Strength days go in `workouts` as type `strength` with their focus (`session_type`) and no exercises yet.
    With `replaces` ({id, status}), the same transaction first retires or removes that plan
    (`plan_cleanup.retire_or_remove_statements`; retiring also lets go its skipped days from this plan's first day),
    and saves nothing (PlanChangedError) if it's no longer the plan with that status.
    """
    plan_id, created_at = str(uuid.uuid4()), now.isoformat(timespec="seconds")
    statements = []
    if replaces is not None:  # before the inserts: the one-plan, one-run-a-day and one-strength-day indexes
        old_id = replaces["id"]
        statements += [fail_batch_unless_exists(
            user_id, old_id, "SELECT 1 FROM plans WHERE id = ? AND user_id = ? AND status = ?",
            (old_id, user_id, replaces["status"])),
            *retire_or_remove_statements(old_id, skipped_from=goal_first_day(goal))]
    statements += [(
        "INSERT INTO plans (id, user_id, goal_type, target_date, days_per_week, strength_days_per_week,"
        " strength_session_minutes, strength_goal, status, start_date, weeks_total, rationale, created_at,"
        " progression, max_run_min, first_day) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)",
        (plan_id, user_id, goal["goal_type"], goal["target_date"], goal["run_days"], goal["strength_days"],
         # A build started before these keys has a goal without them: 30-min sessions, running, balanced, no cap.
         goal.get("strength_session_minutes", DEFAULT_STRENGTH_SESSION_MINUTES),
         goal.get("strength_goal", DEFAULT_STRENGTH_GOAL),
         goal["start_date"], goal["weeks_total"], plan["rationale"], created_at,
         goal.get("progression", DEFAULT_PROGRESSION), goal.get("max_run_min"), goal_first_day(goal)),
    )]
    runs = [workout for workout in plan["workouts"] if workout["session_type"] != "strength"]
    bands = heart_rate_bands(read_heart_rate(database, user_id))
    statements += [planner_workout_insert(workout, user_id, plan_id, None, created_at, bands) for workout in runs]
    statements += [plan_week_upsert(plan_id, week) for week in plan["weeks"]]
    strength = [workout for workout in plan["workouts"] if workout["session_type"] == "strength"]
    statements += [strength_day_insert(user_id, plan_id, workout["date"], workout["title"], workout["why_today"],
                                       created_at) for workout in strength]
    try:
        database.batch(statements)  # one transaction on both back ends: a failure saves nothing
    except (sqlite3.IntegrityError, TursoSqlError):
        if replaces is not None:  # the guard failed (or an index did, as the plan changed): say why
            _raise_if_plan_changed(_current_plan_key(database, user_id), replaces)
        raise
    return plan_id, len(runs), len(strength)


def _print_step(label: str, step: str, seconds: float) -> None:
    """One step's timing line, `<label>: <step> <whole seconds> s`: fixed text, never her data."""
    print(f"{label}: {step} {round(seconds)} s")


def _print_call(label: str, step: str, result: dict) -> None:
    """A coach call's timing line: its own time (`ask_coach`'s `duration_ms`), who answered with its tokens, and its
    tries."""
    print(f"{label}: {call_line(result, step)}{_describe_attempts(result)}")


@contextmanager
def _timed(label: str, step: str):
    """Print the step's timing line when it ends, failed or not."""
    started = time.monotonic()
    try:
        yield
    finally:
        _print_step(label, step, time.monotonic() - started)


def _describe_attempts(result: dict) -> str:
    """A coach call's tries for its timing line, e.g. ` (tries: 120 s invalid: run_cap; 95 s ok)`, or "" for one
    try that passed. Only outcomes and rule labels, never a problem's text (it quotes her plan)."""
    attempts = result.get("attempts") or []
    if [attempt["outcome"] for attempt in attempts] in ([], ["ok"]):
        return ""
    tries = [f"{attempt['seconds']} s {attempt['outcome']}"
             + (f": {', '.join(attempt['rules'])}" if attempt.get("rules") else "") for attempt in attempts]
    return f" (tries: {'; '.join(tries)})"


def write_strength_workouts(database: Database, secrets: dict, user_id: str, plan_id: str, today: date,
                            label: str, client=None, budget_s: float = CLIENT_TIMEOUT_S) -> bool:
    """Give the plan's planned strength days that need a workout (`strength_days.needs_workout_where`: without
    exercises, or, from the earliest change day an hour from now, unsent days written for another session length or
    strength goal: the same first day as the app's change) their GM2 workout: a focus the plan already has a workout
    for at the plan's session length and goal (its newest such day of that focus) gets a copy; for each other focus
    the strength coach is asked once, for that length and goal (all foci at the same time), and its workout stored on
    every such day.
    A day keeps its old workout until a replacement is stored, and a reply for a length or goal the plan no longer has
    is dropped. Every call shares `budget_s`; none starts with under MIN_RETRY_S left. Prints each call's time.
    Never raises: a failed focus leaves its days as they were (without exercises, or with their old workout). Then her
    next weights go on every unsent upcoming day (`try_strength_progression`). Returns whether every focus got its
    workout. Prints fixed text only."""
    # Imported here: strength_generation → exercise_catalog reads this module's settings file at import.
    from backend.strength_generation import build_strength_request, generate_strength_workout, to_speediance_plan

    ends = time.monotonic() + budget_s
    # A plan's strength days are never before its first day, so the plan's start needs no clamp here.
    rewrite_from = earliest_change_day(datetime.now(timezone.utc) + BUILD_ALLOWANCE, today).isoformat()
    needs_sql, needs_args = needs_workout_where(plan_id, rewrite_from)
    rows = database.batch([
        copy_workouts_statement(plan_id, rewrite_from),  # one workout per focus, as a new plan stores it
        (f"SELECT DISTINCT {strength_kind_sql('workouts')} AS kind,"
         " (SELECT strength_session_minutes FROM plans WHERE id = ?) AS session_minutes,"
         f" {plan_goal_sql('?')} AS strength_goal FROM workouts"
         f" WHERE {needs_sql} ORDER BY kind", (plan_id, plan_id, *needs_args)),
    ])
    requests, failed = {}, {}  # focus → its request; focus → why it got no workout
    for row in rows:
        focus = row["kind"]
        try:  # the database reads stay on this thread
            requests[focus] = build_strength_request(
                database, user_id, focus, today, for_whole_plan=True, session_minutes=row["session_minutes"],
                strength_goal=row["strength_goal"])
        except Exception as error:  # the type only: a message could quote her data
            failed[focus] = type(error).__name__
    left_s = ends - time.monotonic()
    if left_s < MIN_RETRY_S:
        failed.update((focus, "no time left") for focus in requests)
    elif requests:
        # Only the Claude calls run on threads (no database there); each waits at most what's left of the budget.
        # Each workout is saved as soon as it's back, so a Lambda stopped meanwhile keeps the ones already in.
        with ThreadPoolExecutor(max_workers=len(requests)) as pool:
            calls = {pool.submit(generate_strength_workout, secrets, request, client, left_s): focus
                     for focus, request in requests.items()}
            for call in as_completed(calls):
                focus = calls[call]
                request = requests[focus]
                try:
                    result = call.result()
                    _print_call(label, f"{focus} strength call", result)
                    if not result["ok"]:
                        failed[focus] = f"planner {result['status']}"
                        continue
                    database.execute(*store_workout_statement(
                        plan_id, rewrite_from, focus, json.dumps(to_speediance_plan(result["workout"])),
                        request["session_minutes"], request["strength_goal"]))
                except Exception as error:  # the type only: a message could quote her data
                    failed[focus] = type(error).__name__
    for focus, reason in sorted(failed.items()):
        print(f"{label}: {focus} strength workout failed ({reason}); its days keep what they had", file=sys.stderr)
    try_strength_progression(database, user_id, today, label)  # so the coach's workout never brings light weights back
    return not failed


def fill_strength_days(database: Database, secrets: dict, plan_id: str, today: date, client=None) -> None:
    """The plan-build Lambda's job after she changed her strength days, session length or strength goal in the app:
    `write_strength_workouts` for the plan while it's still active (its first day worked out now, at job time, as the
    app's change did). A failure leaves
    those days as they were (`--strength-only` tries again). Prints fixed text and the plan id's start only.

    New days already copy their focus's workout when saved, so this only asks for a focus the plan has none for at
    its length and goal, at most once per focus. Two changes within its minutes can each ask the coach for the same
    focus: one paid call too many, never a wrong workout (a reply for a length or goal the plan no longer has is
    dropped)."""
    label = f"strength fill {plan_id[:8]}"
    rows = database.execute("SELECT user_id FROM plans WHERE id = ? AND status = 'active'", (plan_id,))
    if not rows:
        print(f"{label}: plan not active; nothing was asked", file=sys.stderr)
        return
    write_strength_workouts(database, secrets, rows[0]["user_id"], plan_id, today, label, client)


def generate_plan(creds: dict, goal: dict, client=None, choice: tuple[str, str] | None = None) -> dict:
    """Ask the planner for a new plan (`choice`: a (provider, model) for this call, in place of the task table's).
    Never raises for a failed call.

    Returns {ok, status, error_type?, usage, duration_ms, provider?, model?, plan?}.
    """
    return ask_coach(creds, lambda planner: planner.generate_plan(goal), client, choice=choice)


def run_generation(database: Database, secrets: dict, run_id: str, today: date, client=None) -> None:
    """The app's background build: the command's steps, each recorded on the run row so the app can follow it.

    analysing → paces (claimed, so a second delivery of the event asks nothing; refuse a clash; Claude) → scheduling
    (save) → done, so the app leaves Generating as soon as the plan is saved. Then the COROS sync (its result marked on
    the row, which ends the app's watch-sync "on its way" line), then the strength
    workouts (all foci at once) in what's left of the plan call's CLIENT_TIMEOUT_S. A saved plan never shows failed:
    a COROS failure only leaves the watch for the nightly check, and a strength failure or timeout only leaves those
    days without exercises. Anything before the save ends failed. A run no longer running (or stale, or already
    claimed) asks nothing. The start date was set when the app asked, so a build that ran past midnight still syncs
    from the plan's first day.
    Output is fixed text plus the run id, never the goal: one timing line per step (`_print_step`) and the total.
    """
    def now() -> datetime:
        return datetime.now(timezone.utc)

    label = f"plan generation {run_id}"
    started = time.monotonic()
    found = plan_generation_runs.claim_run(database, run_id, now())
    if found is None:
        print(f"{label}: not running or already claimed; nothing was asked", file=sys.stderr)
        return
    user_id, goal = found
    replaces = goal.pop("replaces_plan", None)  # the plan this build replaces: never sent to the planner
    try:
        with _timed(label, "checks and COROS read"):
            replaces = check_no_current_plan(database, user_id, goal_first_day(goal), today, replaces)
            secrets = user_credentials(database, secrets, user_id)  # her stored logins, never the secret's
            coros = CorosSession(secrets)  # one sign-in for today's runs and the sync
            goal = dict(goal, held_before_start=read_held_before_start(database, user_id, goal_first_day(goal), today,
                                                                       coros), heart_rate=read_heart_rate(database, user_id),
                        goal_run=goal_run_targets(goal["goal_type"], goal.get("progression", DEFAULT_PROGRESSION),
                                                  read_easy_min_per_km(database, user_id, today)))
        asked_at = time.monotonic()
        result = generate_plan(secrets, goal, client)
        strength_budget_s = CLIENT_TIMEOUT_S - (time.monotonic() - asked_at)  # the plan call's 540 s, shared
        _print_call(label, "plan call", result)
        if not result["ok"]:
            plan_generation_runs.finish_run(database, run_id, "failed", now())
            print(f"{label}: failed (planner {result['status']}); nothing was saved", file=sys.stderr)
            return
        plan_generation_runs.set_step(database, run_id, "scheduling", now())
        with _timed(label, "save"):
            plan_id, saved, strength_saved = save_plan(database, user_id, goal, result["plan"], now(), replaces)
    except Exception as error:  # the type only (a message could quote her goal); the app shows its usual failure
        plan_generation_runs.finish_run(database, run_id, "failed", now())
        changed = isinstance(error, PlanChangedError)
        reason = "the current plan changed while building" if changed else type(error).__name__
        print(f"{label}: failed ({reason}); nothing was saved", file=sys.stderr)
        return
    # Done before the sync: the plan is saved, and the nightly check syncs the week anyway.
    plan_generation_runs.finish_run(database, run_id, "done", now(), plan_id=plan_id)
    print(f"{label}: done, {saved} runs and {strength_saved} strength days saved")
    _print_step(label, "done after", time.monotonic() - started)
    # After done: neither a failed sync nor a Lambda timeout during these steps turns the saved plan into failed.
    # sync_calendar starts the day after the one it's given: never after the plan's first day.
    sync_from = min(today, date.fromisoformat(goal_first_day(goal)) - timedelta(days=1))
    try:
        with _timed(label, "COROS sync"):
            sync_calendar(database, secrets, user_id, sync_from, coros=coros)
        synced = True
    except Exception as error:
        synced = False
        print(f"{label}: COROS sync failed ({type(error).__name__}); the nightly check adds the week",
              file=sys.stderr)
    # Ends the app's watch-sync "on its way" line before the long strength step; a failed mark ends at 16 min.
    try:
        plan_generation_runs.mark_watch_sync(database, run_id, synced, now())
    except Exception as error:
        print(f"{label}: watch sync result not saved ({type(error).__name__})", file=sys.stderr)
    write_strength_workouts(database, secrets, user_id, plan_id, today, label, client, strength_budget_s)
    _print_step(label, "total", time.monotonic() - started)


def format_workout_lines(workout: dict) -> list[str]:
    """A workout's line (weekday, date, type, minutes, HR target, title) and its WHY TODAY line."""
    weekday = date.fromisoformat(workout["date"]).strftime("%a")
    return [
        f"  {weekday} {workout['date'][5:]}  {workout.get('session_type', ''):<14}"
        f"{workout.get('duration_min', ''):>4} min  {workout.get('hr_target') or '-':<20}{workout.get('title')}"
        + (" ★ benchmark" if workout.get("session_type") == "benchmark" else ""),
        f"      why: {workout.get('why_today')}",
    ]


def format_plan(result: dict) -> str:
    if not result.get("ok"):
        return format_failure("No plan", result)
    plan = result["plan"]
    lines = []
    for week in plan.get("weeks", []):
        lines += ["", f"Week {week.get('week')} · {week.get('title')} · {week.get('phase')}{' · deload' if week.get('deload') else ''}"
                      f" · {week.get('weekly_run_min')} run min · {week.get('focus')}"]
        for workout in plan.get("workouts", []):
            if workout.get("week") != week.get("week"):
                continue
            lines += format_workout_lines(workout)
    lines += ["", f"Why: {plan.get('rationale')}"]
    lines.append(f"({describe_call(result)}; took {result.get('duration_ms')} ms)")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.plan_generation", description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the plan; write nothing")
    parser.add_argument("--config", type=Path, default=CONFIG_PATH, help="the settings file (default: %(default)s)")
    parser.add_argument("--user-id", help="whose plan (default: the only user)")
    parser.add_argument("--strength-only", action="store_true",
                        help="only ask the strength coach for the current plan's strength days without exercises")
    # Read at call time, so a provider listed after import (a test's) can be picked.
    parser.add_argument("--provider", choices=sorted(workout_planners.PROVIDERS),
                        help="dry run only: the coach's provider for this run (needs --model)")
    parser.add_argument("--model", help="dry run only: the coach's model for this run")
    args = parser.parse_args(argv)
    if args.strength_only and args.dry_run:
        parser.error("--strength-only can't be a dry run")
    if (args.provider or args.model) and not args.dry_run:
        parser.error("--provider and --model are for a dry run only")
    if args.provider and not args.model:
        parser.error("--provider needs --model")
    choice = (args.provider or workout_planners.COACH_TASKS["new_plan"][0], args.model) if args.model else None
    with cli_failures((PlanInputsError, PlanGenerationError)) as stage:
        if args.strength_only:
            return _fill_strength_workouts(args.user_id)
        now = datetime.now(timezone.utc)
        today = now.astimezone(MELBOURNE).date()
        goal = goal_from_inputs(load_plan_inputs(args.config), today, now)
        print(f"Goal: {goal['goal_type']}, {goal['first_day']} to {goal['target_date']} ({goal['weeks_total']} weeks)")
        if choice:
            print(f"Coach: {choice[0]} {choice[1]} (this run only)")
        tasks = ("new_plan",) if args.dry_run else ("new_plan", "strength_workout")
        secrets = fill_from_env(get_secrets(), workout_planners.task_keys(*tasks, choice=choice))
        goal = dict(goal, goal_run=goal_run_targets(goal["goal_type"], goal["progression"], None))
        if not args.dry_run:  # every refusal comes before the paid call
            database = connect(secrets)
            print(f"database: {backend_name(database)}")
            user_id = resolve_user_id(database, args.user_id)
            check_no_current_plan(database, user_id, goal["first_day"], today)
            secrets = user_credentials(database, secrets, user_id)
            coros = CorosSession(secrets)  # one sign-in for today's runs and the sync
            goal = dict(goal, held_before_start=read_held_before_start(
                database, user_id, goal["first_day"], today, coros), heart_rate=read_heart_rate(database, user_id),
                goal_run=goal_run_targets(goal["goal_type"], goal["progression"],
                                          read_easy_min_per_km(database, user_id, today)))
        stage.name = "plan generation"
        result = generate_plan(secrets, goal, choice=choice)
        print(format_plan(result))
        _print_call("plan generation", "plan call", result)
        if not result["ok"]:
            return 1
        if args.dry_run:
            print("Dry run: nothing was saved.")
            return 0
        stage.name = "database"
        with _timed("plan generation", "save"):
            plan_id, saved, strength_saved = save_plan(database, user_id, goal, result["plan"],
                                                       datetime.now(timezone.utc))
        print(f"saved: {goal['weeks_total']} weeks, {saved} runs, {strength_saved} strength days")
        print("saved; if the COROS sync fails, the nightly check (or python -m backend.calendar_sync) adds the week")
        stage.name = "COROS sync"
        try:
            with _timed("plan generation", "COROS sync"):
                sync_calendar(database, secrets, user_id, today, coros=coros)
        finally:  # the app build's order: sync, then strength, which runs (and never raises) even if the sync failed
            write_strength_workouts(database, secrets, user_id, plan_id, today, "strength")
        return 0


def _fill_strength_workouts(user_id_arg: str | None) -> int:
    """`--strength-only`: the current plan's strength days without exercises, and its upcoming unsent days written
    for another session length, get their workout. Exit 1 if any fails."""
    secrets = fill_from_env(get_secrets(), workout_planners.task_keys("strength_workout"))
    database = connect(secrets)
    print(f"database: {backend_name(database)}")
    user_id = resolve_user_id(database, user_id_arg)
    plan = read_current_plan(database, user_id)
    if plan is None:
        raise PlanGenerationError("no active or paused plan; nothing was asked")
    if not write_strength_workouts(database, secrets, user_id, plan["id"], datetime.now(MELBOURNE).date(), "strength"):
        return 1
    print("strength: every planned strength day has its exercises")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
