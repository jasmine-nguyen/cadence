"""Hold week from the app (POST /plan/hold-week): next plan week becomes a hold week, so the plan stops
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
from backend.plan_overview import PlanChangeError, busy_plan_refusal, plan_last_day, read_plan_state
from backend.plan_pause import earliest_change_day
from backend.planned_workouts import (
    guarded_copy_insert,
    parse_steps,
    next_plan_week_start,
    planned_run_minutes,
    read_plan_workouts,
    replace_all_or_fail,
    save_app_change,
    step_minutes,
)
from backend.workout_steps import BENCHMARK_SESSION_TYPE, run_step_minutes, scalable_run_seconds, shorten_run_steps

REASON = "Next week held at this week's level in the app."


class HoldWeekError(PlanChangeError):
    """A hold that can't be made."""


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
    fixed, steps, keep = [], {}, {}
    for row in planned:
        parsed = parse_steps(row.get("steps_json"))
        if row["id"] in changeable_ids and parsed is not None and parsed[1] > 0:
            steps[row["id"]], keep[row["id"]] = parsed[0], row.get("session_type") == BENCHMARK_SESSION_TYPE
        else:
            fixed.append(_whole_minutes(row))

    def over(candidate: dict) -> bool:
        runs = fixed + [round(run_step_minutes(run)) for run in candidate.values()]
        return sum(runs) > cap_week or any(run > cap_run for run in runs)

    if not over(steps):
        return {"shortened": {}, "already_held": True}
    if cap_run == 0:  # no running time this week: holding at 0 would cut every run to a token 30 s
        raise HoldWeekError("cant_hold")

    def scaled(run_id: str, run: list[dict], target_s: float) -> list[dict]:
        """`run` with its shortenable seconds scaled so its running seconds reach `target_s`."""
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
    capped = {run_id: (scaled(run_id, run, cap_run * 60) if round(run_step_minutes(run)) > cap_run else run)
              for run_id, run in steps.items()}
    # Then one shared factor over the week. Whole-minute rounding per run can tip the sum over by a minute or two, so
    # each try aims a minute lower (at most one per run).
    candidate = {run_id: on_watch(run_id, run) for run_id, run in capped.items()}
    scalable = sum(scalable_run_seconds(run, keep[run_id]) for run_id, run in capped.items())
    fixed_s = sum(fixed) * 60 + sum(run_step_minutes(run) * 60 for run in capped.values()) - scalable
    for slack in range(len(capped) + 1):
        if not over(candidate):
            shortened = {run_id: run for run_id, run in candidate.items() if run != steps[run_id]}
            return {"shortened": shortened, "already_held": False}
        if scalable <= 0:
            break
        factor = ((cap_week - slack) * 60 - fixed_s) / scalable
        candidate = {run_id: on_watch(run_id, shorten_run_steps(run, max(factor, 0), keep[run_id]))
                     for run_id, run in capped.items()}
    raise HoldWeekError("cant_hold")


def hold_refusal(start: date, today: date, last_day: date) -> str | None:
    """Why next plan week can't be held on `today` (plan from `start` to `last_day`): `not_started`, `last_week` (no
    next plan week), else None. Today's "ease the plan?" card asks the same, so it only offers a hold that can work."""
    if today < start:
        return "not_started"
    if next_plan_week_start(start, today) > last_day:
        return "last_week"
    return None


def hold_next_week(database: Database, user_id: str, today: date, now: datetime) -> dict:
    """Turn her active plan's next plan week into a hold week (`plan_hold`), saved in one batch.

    `today` is her local date and `now` the aware time. Raises HoldWeekError (nothing saved): `no_active_plan` (none,
    or paused), `plan_building`, `check_in_running`, `pace_change_running`, `not_started`, `last_week` (no next plan
    week), `cant_hold`, or `plan_changed` (the nightly check saved one of the runs meanwhile). Returns {weekStart, shortened, alreadyHeld}.
    """
    plan = read_plan_state(database, user_id, now)
    if code := busy_plan_refusal(plan):
        raise HoldWeekError(code)
    start = date.fromisoformat(plan["start_date"])
    if code := hold_refusal(start, today, plan_last_day(plan["start_date"], plan["weeks_total"], plan["last_run_day"])):
        raise HoldWeekError(code)
    next_monday = next_plan_week_start(start, today)

    week_start = next_monday.isoformat()
    rows = read_plan_workouts(database, user_id, plan["id"], (next_monday - timedelta(weeks=1)).isoformat(),
                              (next_monday + timedelta(days=6)).isoformat())
    this_week = [row for row in rows if row["scheduled_date"] < week_start]
    next_week = [row for row in rows if row["scheduled_date"] >= week_start]
    earliest = earliest_change_day(now, today).isoformat()
    changeable = {row["id"] for row in next_week if row["scheduled_date"] >= earliest}
    hold = plan_hold(this_week, next_week, changeable)
    result = {"weekStart": week_start, "shortened": len(hold["shortened"]),
              "alreadyHeld": hold["already_held"]}
    if not hold["shortened"]:
        return result

    adjustment_id, created_at = str(uuid.uuid4()), now.isoformat()
    # The plan rows already hold every copied column (`why_today` as saved); the batch's guard catches a stale one.
    held_rows = [row for row in next_week if row["id"] in hold["shortened"]]
    days = {row["id"]: row["scheduled_date"] for row in held_rows}
    statements = replace_all_or_fail(list(days), adjustment_id, user_id, plan["id"], "fatigue", REASON, created_at)
    for row in held_rows:
        steps = hold["shortened"][row["id"]]
        shorter = {**row, "steps_json": json.dumps(steps), "planned_duration_s": round(step_minutes(steps) * 60)}
        statements.append(guarded_copy_insert(shorter, user_id, plan["id"], adjustment_id, row["scheduled_date"],
                                              row["why_today"], created_at))
    if not save_app_change(database, statements, adjustment_id, days):
        raise HoldWeekError("plan_changed")
    return result
