""""This is too much" from the app (POST /plan/hold-week): next plan week becomes a hold week, so the plan stops
growing for one week without changing its whole pace.

Next week's running minutes (walks left out, `run_step_minutes`) become no more than this week's, and no run longer
than this week's longest. This week's level is every one of its runs at its planned length, skipped and missed ones
too, so pressing twice gives the same answer. Next week's still-planned runs from the earliest change day on are
shortened (run steps only: warm-ups, cool-downs, walks and the benchmark's 5-minute steady step keep their length),
never removed; its days and kinds of run stay. Later weeks are untouched. Plain code, no Claude (ADR-009).

Saved like every plan change: the old rows become 'replaced' and copies carry one 'app_edit' 'fatigue' adjustment,
all or nothing (`replace_all_or_fail`), so a run the nightly check saves meanwhile is never changed.

Imports only the database and plan helpers, so the app server's cold start stays free of COROS and Claude.
"""

import json
import uuid
from datetime import date, datetime, timedelta

from backend.db import Database
from backend.plan_overview import plan_last_day
from backend.plan_pause import earliest_change_day
from backend.planned_workouts import (
    guarded_copy_insert,
    parse_steps,
    plan_week_start,
    planned_run_minutes,
    read_plan_workouts,
    read_workout_for_copy,
    replace_all_or_fail,
    save_app_change,
    step_minutes,
)
from backend.strength_schedule import read_plan_state
from backend.workout_steps import run_step_minutes, scalable_run_seconds, shorten_run_steps

REASON = "Next week held at this week's level in the app."


class HoldWeekError(ValueError):
    """A hold that can't be made; `code` is fixed text the app maps to a message."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _whole_minutes(row: dict) -> int:
    """A row's planned running minutes, whole (`round`, as the coach's checks count them); 0 for a distance-only run."""
    return round(planned_run_minutes(row) or 0)


def plan_hold(this_week: list[dict], next_week: list[dict], changeable_ids: set[str]) -> dict:
    """Which of next week's runs to shorten so its running minutes are at most this week's and none is over this
    week's longest, all in whole minutes. Rows: {id, steps_json, session_type, status}; only next week's planned rows
    count, and only `changeable_ids` with timed steps may shorten (the rest count at full length).

    Returns {"shortened": {id: new steps}, "already_held": bool}; raises HoldWeekError("cant_hold") when the
    shortest steps still leave it over.
    """
    levels = [_whole_minutes(row) for row in this_week]
    cap_week, cap_run = sum(levels), max(levels, default=0)
    planned = [row for row in next_week if row["status"] == "planned"]
    fixed = {row["id"]: _whole_minutes(row) for row in planned}
    steps, keep = {}, {}
    for row in planned:
        parsed = parse_steps(row.get("steps_json"))
        if row["id"] in changeable_ids and parsed is not None and parsed[1] > 0:
            steps[row["id"]], keep[row["id"]] = parsed[0], row.get("session_type") == "benchmark"
            del fixed[row["id"]]

    def minutes(candidate: dict) -> list[int]:
        return list(fixed.values()) + [round(run_step_minutes(run)) for run in candidate.values()]

    def over(candidate: dict) -> bool:
        runs = minutes(candidate)
        return sum(runs) > cap_week or any(run > cap_run for run in runs)

    if not over(steps):
        return {"shortened": {}, "already_held": True}
    if cap_run == 0:  # no running time this week: holding at 0 would cut every run to a token 30 s
        raise HoldWeekError("cant_hold")

    def scaled(candidate: dict, target_s: float, run_id: str) -> list[dict]:
        """`run_id`'s steps with its shortenable seconds scaled so its running seconds reach `target_s`."""
        run = candidate[run_id]
        scalable = scalable_run_seconds(run, keep[run_id])
        if scalable <= 0:
            return run
        factor = (target_s - (run_step_minutes(run) * 60 - scalable)) / scalable
        return shorten_run_steps(run, max(factor, 0), keep[run_id]) if factor < 1 else run

    def on_watch(run_id: str, run: list[dict]) -> list[dict]:
        """`run`, cut further if needed so its whole total minutes drop: the nightly sync matches watch entries by
        title and whole minutes, so a cut that keeps them would leave the old, longer run on the watch. When that
        can't be done (30 s floors), the run stays as planned."""
        original = steps[run_id]
        whole = round(step_minutes(original))
        if run == original or round(step_minutes(run)) < whole:
            return run
        scalable = scalable_run_seconds(original, keep[run_id])
        cut = step_minutes(original) * 60 - ((whole - 1) * 60 + 15)  # 15 s past a whole minute rounds down to it
        if 0 < cut < scalable:
            shorter = shorten_run_steps(original, (scalable - cut) / scalable, keep[run_id])
            if round(step_minutes(shorter)) < whole:
                return shorter
        return original

    # First, no run over this week's longest.
    capped = {run_id: (scaled(steps, cap_run * 60, run_id) if round(run_step_minutes(run)) > cap_run else run)
              for run_id, run in steps.items()}
    # Then one shared factor over the week. Whole-minute rounding per run can tip the sum over by a minute or two, so
    # each try aims a minute lower (at most one per run).
    candidate = {run_id: on_watch(run_id, run) for run_id, run in capped.items()}
    for slack in range(len(capped) + 1):
        if not over(candidate):
            shortened = {run_id: run for run_id, run in candidate.items() if run != steps[run_id]}
            return {"shortened": shortened, "already_held": False}
        scalable = sum(scalable_run_seconds(run, keep[run_id]) for run_id, run in capped.items())
        fixed_s = sum(fixed.values()) * 60 + sum(run_step_minutes(run) * 60 for run in capped.values()) - scalable
        if scalable <= 0:
            break
        factor = ((cap_week - slack) * 60 - fixed_s) / scalable
        candidate = {run_id: on_watch(run_id, shorten_run_steps(run, max(factor, 0), keep[run_id]))
                     for run_id, run in capped.items()}
    raise HoldWeekError("cant_hold")


def hold_next_week(database: Database, user_id: str, today: date, now: datetime) -> dict:
    """Turn her active plan's next plan week into a hold week (`plan_hold`), saved in one batch.

    `today` is her local date and `now` the aware time. Raises HoldWeekError (nothing saved): `no_active_plan` (none,
    or paused), `plan_building`, `check_in_running`, `not_started`, `last_week` (no next plan week), `cant_hold`, or
    `plan_changed` (the nightly check saved one of the runs meanwhile). Returns {weekStart, shortened, alreadyHeld}.
    """
    plan = read_plan_state(database, user_id, now)
    if plan is None:
        raise HoldWeekError("no_active_plan")
    if plan["build_running"]:
        raise HoldWeekError("plan_building")
    if plan["check_in_running"]:
        raise HoldWeekError("check_in_running")
    start = date.fromisoformat(plan["start_date"])
    if today < start:
        raise HoldWeekError("not_started")
    next_monday = plan_week_start(start, today) + timedelta(weeks=1)
    if next_monday > plan_last_day(plan["start_date"], plan["weeks_total"], plan["last_run_day"]):
        raise HoldWeekError("last_week")

    rows = read_plan_workouts(database, user_id, plan["id"], (next_monday - timedelta(weeks=1)).isoformat(),
                              (next_monday + timedelta(days=6)).isoformat())
    this_week = [row for row in rows if row["scheduled_date"] < next_monday.isoformat()]
    next_week = [row for row in rows if row["scheduled_date"] >= next_monday.isoformat()]
    earliest = earliest_change_day(now, today).isoformat()
    changeable = {row["id"] for row in next_week if row["scheduled_date"] >= earliest}
    hold = plan_hold(this_week, next_week, changeable)
    result = {"weekStart": next_monday.isoformat(), "shortened": len(hold["shortened"]),
              "alreadyHeld": hold["already_held"]}
    if not hold["shortened"]:
        return result

    adjustment_id, created_at = str(uuid.uuid4()), now.isoformat()
    days = {row["id"]: row["scheduled_date"] for row in next_week if row["id"] in hold["shortened"]}
    statements = replace_all_or_fail(list(days), adjustment_id, user_id, plan["id"], "fatigue", REASON, created_at)
    for workout_id, day in days.items():
        row = read_workout_for_copy(database, user_id, workout_id)
        new_steps = json.dumps(hold["shortened"][workout_id])
        shorter = {**row, "steps_json": new_steps, "planned_duration_s": round(parse_steps(new_steps)[1] * 60)}
        statements.append(guarded_copy_insert(shorter, user_id, plan["id"], adjustment_id, day, row["why_today"],
                                              created_at))
    if not save_app_change(database, statements, adjustment_id, days):
        raise HoldWeekError("plan_changed")
    return result
