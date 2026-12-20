"""Changing the plan's pace midway: she picks a new progression and run cap on Plan, and the coach re-plans the weeks
from next Monday at that pace. Today, this week and the past never change, and her strength days stay on their dates.

`start_pace_change` records a running pace change (refused while one runs, without an active plan, when nothing
changes, once the plan already changed that day, during a plan build or a check-in, or with no planned run ahead).
The plan-build Lambda then asks the coach (`run_pace_change`), checks the reply against the new pace
(`plan_validation.check_pace_change`: the weekly rise starts from this week's planned running minutes, so speeding up
never jumps), and saves it all or nothing as one 'app_edit' adjustment linked from the `pace_changes` row: every
planned run from next Monday replaced, the new runs, the week names, the new pace and cap, and the goal date moved
by whole weeks when the slower pace needs them (weeks added that way get her strength days a week,
`strength_schedule.added_weeks_strength_statements`).
If she edited the plan meanwhile (a skip, a move, an added run or strength day), her edit wins and nothing is saved.
Like a check-in, it doesn't stop that night's coach, which sees the changed plan.

Light imports at the top (the app server's cold start); the worker's COROS and Claude code loads inside it.
"""

import json
import uuid
from datetime import date, datetime, timedelta, timezone

from backend import plan_generation_runs
from backend.db import Database
from backend.plan_generation_runs import fail_stale_runs, utc_stamp
from backend.plan_overview import coach_job_refusal, last_plan_day, plan_last_day, read_coach_state
from backend.planned_workouts import (
    fail_batch_if_exists, move_goal_date_statement, next_plan_week_start, plan_week, plan_week_start, plan_week_upsert,
    planner_workout_insert, read_ad_hoc_workouts, read_plan_workouts, read_skipped_workouts,
    WEEK_BASELINE_KEYS, level_rows, read_week_baseline, replace_all_or_fail, whole_minutes,
)
from backend.plan_validation import RULE_REACH_DAYS, full_week_minutes, run_whole_minutes
from backend.strength_days import strength_clash_guard, strength_rule_items
from backend.strength_schedule import added_weeks_strength_statements
from backend.workout_planner import GOAL_SHIFT_DAYS

_FAR_FUTURE = "9999-12-31"
_REASON = "Pace changed: your coach re-planned the weeks ahead."


def _replan_day(plan: dict, today: date) -> date:
    """The day a pace change counts from: today, or the day before the plan's first day when it hasn't started (a
    plan built late on a Sunday starts the Monday after next), so it never re-plans from before the plan starts. A
    plan starting mid-week re-plans from week 2, leaving its short week 1 as built."""
    return max(today, date.fromisoformat(plan["first_day"]) - timedelta(days=1))


def _replan_from(plan: dict, today: date) -> date:
    """The first day of the next plan week (the plan's first day before it starts): where a pace change starts."""
    start = date.fromisoformat(plan["start_date"])
    return next_plan_week_start(start, _replan_day(plan, today))


def _last_day(database: Database, plan: dict) -> date:
    """The plan's last day: its goal date, else its last week's Sunday (from `plan`'s `last_run_day` when it has one,
    `read_coach_state`'s, else read)."""
    if plan["target_date"]:
        return date.fromisoformat(plan["target_date"])
    if "last_run_day" in plan:
        return plan_last_day(plan["start_date"], plan["weeks_total"], plan["last_run_day"])
    return last_plan_day(database, plan)


def pace_change_running(database: Database, user_id: str, now: datetime) -> bool:
    """Whether a pace change is running; one past `STALE_AFTER` has stopped. Read-only."""
    return plan_generation_runs.job_running(database, "pace_changes", user_id, now)


def start_pace_change(database: Database, user_id: str, progression: str, max_run_min: int | None,
                      now: datetime) -> tuple[str | None, str | None]:
    """Record a running pace change for the worker: (id, None), or (None, refusal) with nothing saved. Refusals:
    'pace_change_running', 'no_active_plan' (none, or paused), 'unchanged' (the plan's own pace and cap),
    'adjusted_tonight' (the plan already changed since Melbourne midnight), 'plan_building', 'check_in_running' and
    'no_weeks_ahead' (no planned run from next Monday). `progression` and `max_run_min` are checked by the caller."""
    from backend.plan_adjustment import adjusted_tonight  # here: it loads COROS and Claude code

    fail_stale_runs(database, "pace_changes", user_id, now)  # frees the one-running index for a new start
    state = read_coach_state(database, user_id, now)
    if coach_job_refusal(state["jobs"], ("pace_change_running",)):
        return None, "pace_change_running"
    plan = state["plan"]
    if plan is None:
        return None, "no_active_plan"
    if (progression, max_run_min) == (plan["progression"], plan["max_run_min"]):
        return None, "unchanged"
    if adjusted_tonight(database, user_id, now):
        return None, "adjusted_tonight"
    if code := coach_job_refusal(state["jobs"], ("plan_building", "check_in_running")):
        return None, code
    replan_from = _replan_from(plan, state["today"])
    if replan_from > _last_day(database, plan) or not database.execute(
            "SELECT 1 FROM workouts WHERE user_id = ? AND plan_id = ? AND status = 'planned' AND scheduled_date >= ?"
            " LIMIT 1", (user_id, plan["id"], replan_from.isoformat())):
        return None, "no_weeks_ahead"
    stamp = utc_stamp(now)
    rows = database.execute(  # no row back: another start won the one-running index
        "INSERT INTO pace_changes (id, user_id, plan_id, status, progression, max_run_min, created_at, updated_at)"
        " VALUES (?, ?, ?, 'running', ?, ?, ?, ?) ON CONFLICT DO NOTHING RETURNING id",
        (str(uuid.uuid4()), user_id, plan["id"], progression, max_run_min, stamp, stamp))
    return (rows[0]["id"], None) if rows else (None, "pace_change_running")


def latest_pace_change(database: Database, user_id: str, now: datetime) -> dict | None:
    """Her newest pace change as {id, status, progression, maxRunMin, fromDate?, before?, after?, goalShiftDays?,
    newTargetDate?}, or None before any. `before`/`after` are {weekRunMin}: this week's and the first re-planned
    week's planned running minutes."""
    fail_stale_runs(database, "pace_changes", user_id, now)
    rows = database.execute(
        "SELECT id, status, progression, max_run_min, summary_json FROM pace_changes WHERE user_id = ?"
        " ORDER BY created_at DESC, rowid DESC LIMIT 1", (user_id,))
    if not rows:
        return None
    row = rows[0]
    summary = json.loads(row["summary_json"]) if row["summary_json"] else {}
    return {"id": row["id"], "status": row["status"], "progression": row["progression"],
            "maxRunMin": row["max_run_min"], **summary}


def finish_pace_change(database: Database, pace_change_id: str, status: str, now: datetime) -> None:
    """End a running pace change; one already ended (e.g. marked stale) is left as it is."""
    plan_generation_runs.finish_job(database, "pace_changes", pace_change_id, status, now)


def build_pace_situation(database: Database, user_id: str, plan: dict, today: date, progression: str,
                         max_run_min: int | None) -> tuple[dict, list[str]]:
    """The coach's data for re-planning from next Monday at `progression` and `max_run_min`, and the ids of the
    planned runs it replaces (read now, so a run she skips or moves while the coach answers fails the save).
    Never her cycle, feedback notes or skip reasons."""
    from backend.plan_adjustment import workout_item
    from backend.recovery_signals import RECOVERY_WINDOW_DAYS, read_daily_signals, summarise_recovery
    from backend.weekly_split import check_weekly_split
    from backend.workout_steps import read_heart_rate

    start = date.fromisoformat(plan["start_date"])
    split = check_weekly_split(plan["days_per_week"], plan["strength_days_per_week"])
    replan_from, last_day = _replan_from(plan, today), _last_day(database, plan)
    baseline = _read_this_week(database, user_id, plan, replan_from)
    estimate = _goal_estimate(database, plan, baseline["week_total_run_min"], replan_from, progression)
    runs =[row for row in read_plan_workouts(database, user_id, plan["id"], replan_from.isoformat(), _FAR_FUTURE)
            if row["status"] == "planned"]
    first_week = plan_week(start, replan_from)
    weeks = database.execute("SELECT week, title, phase, deload, focus FROM plan_weeks WHERE plan_id = ? AND week >= ?"
                             " ORDER BY week", (plan["id"], first_week))
    strength_until = last_day + timedelta(days=max(GOAL_SHIFT_DAYS) + 1)
    situation = {
        "today": today.isoformat(),
        "plan_start_date": plan["start_date"],
        "replan_from": replan_from.isoformat(),
        "first_week": first_week,
        "last_day": last_day.isoformat(),
        "target_date": plan["target_date"],
        "allowed_goal_shift_days": list(GOAL_SHIFT_DAYS) if plan["target_date"] else [0],
        "progression": {"name": progression, "max_run_min": max_run_min},
        "previous_progression": {"name": plan["progression"], "max_run_min": plan["max_run_min"]},
        "this_week": {key: baseline[key] for key in WEEK_BASELINE_KEYS},
        "current_weeks": [dict(week, deload=bool(week["deload"])) for week in weeks],
        "current_workouts": [{key: value for key, value in workout_item(row, start).items() if key != "workout_id"}
                             for row in runs],
        "weekly_split": {"run_days": split.run_days, "strength_days": split.strength_days},
        "strength_days": strength_rule_items(database, user_id, plan["id"], start,
                                             (replan_from - timedelta(days=RULE_REACH_DAYS)).isoformat(),
                                             strength_until.isoformat()),
        "skipped_dates": sorted({row["scheduled_date"] for row in read_skipped_workouts(
            database, user_id, replan_from.isoformat(), _FAR_FUTURE) if row["plan_id"] == plan["id"]}),
        "added_run_dates": sorted({row["scheduled_date"] for row in read_ad_hoc_workouts(
            database, user_id, replan_from.isoformat(), _FAR_FUTURE)}),
        "runs_before_replan": [{"date": run["date"], "session_type": "run"} for run in baseline["runs_before"]],
        "heart_rate": read_heart_rate(database, user_id),
        "recovery": summarise_recovery(read_daily_signals(
            database, user_id, today - timedelta(days=RECOVERY_WINDOW_DAYS - 1), today), today),
    }
    if estimate:  # a hint for goal_shift_days only, never checked
        situation["goal_date_estimate"] = {"fits": estimate["fits"], "weeks_late": estimate["weeks_late"]}
    return situation, [row["id"] for row in runs]


def _read_this_week(database: Database, user_id: str, plan: dict, replan_from: date) -> dict:
    """The level a pace change rises from (`read_week_baseline`): this plan week, or before the plan starts its first
    week as planned, not an empty week before it. A mid-week start's short week 1 counts as a full week
    (`full_week_minutes`), as the new plan's week 2 rose from it, so re-planning week 2 never shrinks it."""
    start = date.fromisoformat(plan["start_date"])
    measured = start if replan_from == start else replan_from - timedelta(days=7)
    baseline = read_week_baseline(database, user_id, plan, measured, replan_from)
    if measured != start or date.fromisoformat(plan["first_day"]) <= start:
        return baseline
    runs = [whole_minutes(row) for row in level_rows(read_plan_workouts(
        database, user_id, plan["id"], start.isoformat(), (start + timedelta(days=6)).isoformat(),
        with_moved_copy=True))]
    if not runs:  # nothing planned in week 1: read_week_baseline's own fallback holds
        return baseline
    return {**baseline,
            "week_total_min": full_week_minutes([run.total for run in runs], plan["days_per_week"]),
            "week_total_run_min": full_week_minutes([run.running for run in runs], plan["days_per_week"])}


def _goal_estimate(database: Database, plan: dict, this_week_run_min: int, replan_from: date,
                   progression: str) -> dict | None:
    """`goal_date_estimate.estimate_pace_change` for the plan, or None without a goal date."""
    if not plan["target_date"]:
        return None
    from backend.goal_date_estimate import estimate_pace_change  # here: it loads plan_generation

    [row] = database.execute("SELECT goal_type FROM plans WHERE id = ?", (plan["id"],))
    return estimate_pace_change(plan, row["goal_type"], this_week_run_min, replan_from, progression)


def estimate_pace(database: Database, user_id: str, plan: dict, progression: str, today: date) -> dict | None:
    """Whether her active `plan` at `progression` from next Monday would still make its goal date ({fits,
    weeks_late, ready_by}), or None without a goal date: the pace sheet's guide. Plain code, read-only."""
    if not plan["target_date"]:
        return None
    replan_from = _replan_from(plan, today)
    baseline = _read_this_week(database, user_id, plan, replan_from)
    return _goal_estimate(database, plan, baseline["week_total_run_min"], replan_from, progression)


def _save_statements(database: Database, user_id: str, plan: dict, pace_change_id: str, change: dict,
                     situation: dict, workout_ids: list[str], reply: dict, now: datetime) -> list[tuple[str, tuple]]:
    """The checked re-plan as one all-or-nothing batch (after `run_coach_job`'s "not already changed today" guard):
    rolled back when a run it replaces is no longer planned, or when a strength day she added meanwhile clashes with
    a new run."""
    from backend.workout_steps import heart_rate_bands

    adjustment_id, stamp = str(uuid.uuid4()), utc_stamp(now)
    bands = heart_rate_bands(situation["heart_rate"])
    statements = replace_all_or_fail(workout_ids, adjustment_id, user_id, plan["id"], "reschedule", _REASON, stamp,
                                     used_ai=True)
    statements += [planner_workout_insert(workout, user_id, plan["id"], adjustment_id, stamp, bands)
                   for workout in reply["workouts"]]
    # Upserts: a plan built before week names has no rows to update.
    statements += [plan_week_upsert(plan["id"], week) for week in reply["weeks"]]
    statements.append(("UPDATE plans SET progression = ?, max_run_min = ? WHERE id = ?",
                       (change["progression"], change["max_run_min"], plan["id"])))
    shift = reply["goal_shift_days"]
    if shift:
        statements.append(move_goal_date_statement(plan["id"], shift // 7, _shifted_last_day(situation, shift)))
    # In the same transaction as the adjustment: this link is how "already changed today" sees a pace change.
    statements.append(("UPDATE pace_changes SET adjustment_id = ?, goal_shift_days = ?, summary_json = ?, updated_at = ?"
                       " WHERE id = ?",
                       (adjustment_id, shift, json.dumps(_summary(situation, reply)), stamp, pace_change_id)))
    run_days = sorted({w["date"] for w in reply["workouts"]})
    guard = strength_clash_guard(user_id, plan["id"], run_days, situation["strength_days"])
    # Seen: her added runs from next Monday, and those just before it (in `runs_before_replan`, which holds them too).
    seen = situation["added_run_dates"] + [run["date"] for run in situation["runs_before_replan"]]
    statements += ([guard] if guard else []) + ([_added_run_guard(user_id, plan["id"], run_days, seen)]
                                                if run_days else [])
    if shift:  # last: the guards above mustn't count the added weeks' new strength days
        first_added = plan_week_start(date.fromisoformat(plan["start_date"]),
                                      date.fromisoformat(situation["last_day"])) + timedelta(weeks=1)
        held = {date.fromisoformat(day) for day in [*run_days, *situation["added_run_dates"],
                                                    *situation["skipped_dates"]]}
        statements += added_weeks_strength_statements(database, user_id, plan, first_added,
                                                      first_added + timedelta(days=shift - 1), held, stamp)
    return statements


def _added_run_guard(user_id: str, plan_id: str, run_days: list[str], seen: list[str]) -> tuple[str, tuple]:
    """A statement that fails its batch when a run she added (`plan_id` NULL, planned) that the coach didn't see
    (`seen`: its added-run dates) is on one of `run_days` or the day either side (two runs a day, or three run days in
    a row; `fail_batch_if_exists`). Added runs are outside the one-live-workout-per-day index, so nothing else catches
    one."""
    near = sorted({(date.fromisoformat(day) + timedelta(days=offset)).isoformat()
                   for day in run_days for offset in (-1, 0, 1)} - set(seen))
    return fail_batch_if_exists(
        user_id, plan_id, "SELECT 1 FROM workouts WHERE user_id = ? AND plan_id IS NULL AND status = 'planned'"
        f" AND scheduled_date IN ({', '.join('?' * len(near))})", (user_id, *near))


def _summary(situation: dict, reply: dict) -> dict:
    """This week's and the first re-planned week's planned running minutes, the goal shift and any new goal date."""
    first_week = situation["first_week"]
    after_min = sum(run_whole_minutes(w) for w in reply["workouts"] if w["week"] == first_week)
    shift = reply["goal_shift_days"]
    summary = {"fromDate": situation["replan_from"],
               "before": {"weekRunMin": situation["this_week"]["week_total_run_min"]},
               "after": {"weekRunMin": after_min}, "goalShiftDays": shift}
    if shift and situation["target_date"]:
        summary["newTargetDate"] = _shifted_last_day(situation, shift)
    return summary


def _shifted_last_day(situation: dict, shift: int) -> str:
    """The plan's last day (its goal date, if it has one) moved `shift` days later, ISO."""
    return (date.fromisoformat(situation["last_day"]) + timedelta(days=shift)).isoformat()


def run_pace_change(database: Database, secrets: dict, pace_change_id: str, today: date, client=None,
                    start_strength_fill=None) -> None:
    """The worker: ask the coach for the weeks ahead at the new pace, save its checked re-plan and update the watch
    (`plan_generation_runs.run_coach_job`'s shared steps). Output is fixed text plus the id."""
    workout_ids: list[str] = []  # the planned runs the re-plan replaces, read with the situation

    def prepare(change: dict, plan: dict, logins: dict):
        situation, ids = build_pace_situation(database, change["user_id"], plan, today, change["progression"],
                                              change["max_run_min"])
        workout_ids.extend(ids)
        return situation, None

    def statements(change: dict, plan: dict, situation: dict, reply: dict) -> list[tuple[str, tuple]]:
        return _save_statements(database, change["user_id"], plan, pace_change_id, change, situation, workout_ids,
                                reply, datetime.now(timezone.utc))

    plan_generation_runs.run_coach_job(
        database, secrets, "pace_changes", pace_change_id, "user_id, plan_id, progression, max_run_min",
        f"pace change {pace_change_id}", today, client,
        plan_generation_runs.CoachJobSteps(
            prepare=prepare, ask=lambda planner, situation: planner.change_pace(situation), reply_key="plan",
            statements=statements),
        start_strength_fill=start_strength_fill)
