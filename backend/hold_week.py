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

from backend.daily_reminder import local_today
from backend.db import Database
from backend.plan_overview import PlanChangeError, busy_plan_refusal, plan_last_day, read_plan_state
from backend.plan_pause import earliest_change_day
from backend.planned_workouts import (
    guarded_copy_insert,
    parse_steps,
    next_plan_week_start,
    read_plan_workouts,
    replace_all_or_fail,
    save_app_change,
    step_minutes,
    week_level_of,
    whole_minutes,
)
from backend.workout_steps import BENCHMARK_SESSION_TYPE, round_minutes, run_step_minutes, run_step_trims

REASON = "Next week held at this week's level in the app."


class HoldWeekError(PlanChangeError):
    """A hold that can't be made."""


def plan_hold(this_week: list[dict], next_week: list[dict], changeable_ids: set[str]) -> dict:
    """Which of next week's runs to shorten so its running minutes are at most this week's and none is over this
    week's longest, all in whole minutes: as close to that level as 15-second trims allow and, among equal totals,
    the longest runs evened down first. Rows: {id, steps_json, session_type, status}; only next week's planned rows
    count, and only `changeable_ids` with timed steps may shorten (the rest count at full length).

    Returns {"shortened": {id: new steps}, "already_held": bool}; raises HoldWeekError("cant_hold") when the
    shortest steps that keep each run's running above 0 minutes still leave it over (or nothing ran this week).
    """
    levels = [whole_minutes(row) for row in this_week]
    cap_week = week_level_of(levels)["week_total_run_min"]
    cap_run = max((run.running for run in levels), default=0)  # her most running in one run
    planned, options = {}, {}  # id → steps as planned; id → {whole running minutes: steps}, none over `cap_run`
    for row in next_week:
        if row["status"] != "planned":
            continue
        parsed = parse_steps(row.get("steps_json"))
        if row["id"] in changeable_ids and parsed is not None and parsed[1] > 0:
            planned[row["id"]] = parsed[0]
            options[row["id"]] = _lengths(parsed[0], row.get("session_type") == BENCHMARK_SESSION_TYPE, cap_run)
        else:  # counts at its full length
            running = whole_minutes(row, parsed).running
            options[row["id"]] = {running: None} if running <= cap_run else {}

    # Pick one length per run: the week's total as close to this week's level as the trims allow, never over; among
    # those, the longest runs evened down first (the lowest lengths, longest first), so a run under the level is only
    # cut when that's what lands the week closest, and a week that already fits stays as planned. A search over every
    # whole-minute total (a few hundred), one run at a time, keeping the best lengths for each total.
    best: dict[int, tuple[tuple[int, ...], dict]] = {0: ((), {})}  # total → (lengths longest first, chosen steps)
    for run_id, lengths in options.items():
        reached: dict[int, tuple[tuple[int, ...], dict]] = {}
        for total, (sorted_lengths, chosen) in best.items():
            for minutes, run in lengths.items():
                new_total = total + minutes
                if new_total > cap_week:
                    continue
                key = tuple(sorted(sorted_lengths + (minutes,), reverse=True))
                if new_total not in reached or key < reached[new_total][0]:
                    reached[new_total] = (key, {**chosen, run_id: run})
        best = reached
    if not best:
        raise HoldWeekError("cant_hold")
    runs = best[max(best)][1]
    shortened = {run_id: runs[run_id] for run_id in planned if runs[run_id] != planned[run_id]}
    return {"shortened": shortened, "already_held": not shortened}


def _lengths(steps: list[dict], keep_benchmark_step: bool, cap_run: int) -> dict[int, list[dict]]:
    """Each whole running minute up to `cap_run` the run can be held at, from as planned down, with the fewest
    15-second trims that reach it (a walk-run's trim is 15 s per repeat, so some minutes are skipped). Never 0 for a
    run planned with running in it: a run cut to 30-second steps that only round to 0 would be a token run."""
    planned = round_minutes(run_step_minutes(steps))
    found = {}
    for trimmed in run_step_trims(steps, keep_benchmark_step):
        minutes = round_minutes(run_step_minutes(trimmed))
        if minutes <= cap_run and (minutes > 0 or planned == 0):
            found.setdefault(minutes, trimmed)
    return found


def hold_refusal(start: date, today: date, last_day: date) -> str | None:
    """Why next plan week can't be held on `today` (plan from `start` to `last_day`): `not_started`, `last_week` (no
    next plan week), else None. Today's "ease the plan?" card asks the same, so it only offers a hold that can work."""
    if today < start:
        return "not_started"
    if next_plan_week_start(start, today) > last_day:
        return "last_week"
    return None


def hold_next_week(database: Database, user_id: str, now: datetime) -> dict:
    """Turn her active plan's next plan week into a hold week (`plan_hold`), saved in one batch.

    `now` is the aware time; her local date comes from the time zone the plan read returns. Three database calls: the
    plan with her time zone and its refusals, the two weeks' runs, and the save. Raises HoldWeekError (nothing saved):
    `no_active_plan` (none, or paused), `plan_building`, `check_in_running`, `pace_change_running`, `not_started`,
    `last_week` (no next plan week), `cant_hold`, or `plan_changed` (the nightly check saved one of the runs
    meanwhile). Returns {weekStart, shortened, alreadyHeld}.
    """
    plan = read_plan_state(database, user_id, now)
    if code := busy_plan_refusal(plan):
        raise HoldWeekError(code)
    today = local_today(plan["timezone"], now)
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
