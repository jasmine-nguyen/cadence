"""Changing the plan's pace midway: she picks a new progression and run cap on Plan, and the coach re-plans the weeks
from next Monday at that pace. Today, this week and the past never change, and her strength days stay on their dates.

`start_pace_change` records a running pace change (refused while one runs, without an active plan, when nothing
changes, once the plan already changed that day, during a plan build or a check-in, or with no planned run ahead).
The plan-build Lambda then asks the coach (`run_pace_change`), checks the reply against the new pace
(`plan_validation.check_pace_change`: the weekly rise starts from this week's planned running minutes, so speeding up
never jumps), and saves it all or nothing as one 'app_edit' adjustment linked from the `pace_changes` row: every
planned run from next Monday replaced, the new runs, the week names, the new pace and cap, and the goal date moved
by whole weeks when the slower pace needs them (weeks added that way hold runs only, like a check-in's restart weeks).
If she edited the plan meanwhile (a skip, a move, an added run or strength day), her edit wins and nothing is saved.
Like a check-in, it doesn't stop that night's coach, which sees the changed plan.

Light imports at the top (the app server's cold start); the worker's COROS and Claude code loads inside it.
"""

import json
import sqlite3
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

from backend import check_in, plan_generation_runs
from backend.db import Database, TursoSqlError
from backend.plan_generation_runs import fail_stale_runs, utc_stamp
from backend.plan_overview import last_plan_day
from backend.planned_workouts import (
    move_goal_date_statement, plan_week, plan_week_start, planner_workout_insert, read_active_plan,
    read_ad_hoc_workouts, read_plan_workouts, read_skipped_workouts, replace_all_or_fail,
)
from backend.plan_validation import RULE_REACH_DAYS, run_seconds
from backend.strength_days import strength_rule_items
from backend.workout_planner import GOAL_SHIFT_DAYS

_FAR_FUTURE = "9999-12-31"
_REASON = "Pace changed: your coach re-planned the weeks ahead."


def _replan_day(plan: dict, today: date) -> date:
    """The day a pace change counts from: today, or the day before the plan's first day when it hasn't started (a
    plan built late on a Sunday starts the Monday after next), so it never re-plans from before the plan starts."""
    return max(today, date.fromisoformat(plan["start_date"]) - timedelta(days=1))


def _replan_from(plan: dict, today: date) -> date:
    """The first day of the next plan week (the plan's first day before it starts): where a pace change starts."""
    start = date.fromisoformat(plan["start_date"])
    return plan_week_start(start, _replan_day(plan, today)) + timedelta(weeks=1)


def _last_day(database: Database, plan: dict) -> date:
    """The plan's last day: its goal date, else its last week's Sunday."""
    return date.fromisoformat(plan["target_date"]) if plan["target_date"] else last_plan_day(database, plan)


def _planned_runs_ahead(database: Database, user_id: str, plan: dict, replan_from: date) -> list[dict]:
    return [row for row in read_plan_workouts(database, user_id, plan["id"], replan_from.isoformat(), _FAR_FUTURE)
            if row["status"] == "planned"]


def pace_change_running(database: Database, user_id: str, now: datetime) -> bool:
    """Whether a pace change is running; one past `STALE_AFTER` has stopped. Read-only."""
    return plan_generation_runs.job_running(database, "pace_changes", user_id, now)


def start_pace_change(database: Database, user_id: str, progression: str, max_run_min: int | None, today: date,
                      now: datetime) -> tuple[str | None, str | None]:
    """Record a running pace change for the worker: (id, None), or (None, refusal) with nothing saved. Refusals:
    'pace_change_running', 'no_active_plan' (none, or paused), 'unchanged' (the plan's own pace and cap),
    'adjusted_tonight' (the plan already changed since Melbourne midnight), 'plan_building', 'check_in_running' and
    'no_weeks_ahead' (no planned run from next Monday). `progression` and `max_run_min` are checked by the caller."""
    from backend.plan_adjustment import adjusted_tonight  # here: it loads COROS and Claude code

    fail_stale_runs(database, "pace_changes", user_id, now)  # frees the one-running index for a new start
    if pace_change_running(database, user_id, now):
        return None, "pace_change_running"
    plan = read_active_plan(database, user_id)
    if plan is None:
        return None, "no_active_plan"
    if (progression, max_run_min) == (plan["progression"], plan["max_run_min"]):
        return None, "unchanged"
    if adjusted_tonight(database, user_id, now):
        return None, "adjusted_tonight"
    if plan_generation_runs.build_running(database, user_id, now):
        return None, "plan_building"
    if check_in.check_in_running(database, user_id, now):
        return None, "check_in_running"
    replan_from = _replan_from(plan, today)
    if replan_from > _last_day(database, plan) or not _planned_runs_ahead(database, user_id, plan, replan_from):
        return None, "no_weeks_ahead"
    pace_change_id, stamp = str(uuid.uuid4()), utc_stamp(now)
    database.execute(
        "INSERT INTO pace_changes (id, user_id, plan_id, status, progression, max_run_min, created_at, updated_at)"
        " VALUES (?, ?, ?, 'running', ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        (pace_change_id, user_id, plan["id"], progression, max_run_min, stamp, stamp))
    if not database.execute("SELECT id FROM pace_changes WHERE id = ?", (pace_change_id,)):
        return None, "pace_change_running"  # another start won the one-running index
    return pace_change_id, None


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
    database.execute("UPDATE pace_changes SET status = ?, updated_at = ? WHERE id = ? AND status = 'running'",
                     (status, utc_stamp(now), pace_change_id))


def build_pace_situation(database: Database, user_id: str, plan: dict, today: date, progression: str,
                         max_run_min: int | None) -> tuple[dict, list[str]]:
    """The coach's data for re-planning from next Monday at `progression` and `max_run_min`, and the ids of the
    planned runs it replaces (read now, so a run she skips or moves while the coach answers fails the save).
    Never her cycle, feedback notes or skip reasons."""
    from backend.plan_adjustment import _restart_facts, workout_item
    from backend.recovery_signals import RECOVERY_WINDOW_DAYS, read_daily_signals, summarise_recovery
    from backend.weekly_split import check_weekly_split
    from backend.workout_steps import read_heart_rate

    start = date.fromisoformat(plan["start_date"])
    split = check_weekly_split(plan["days_per_week"], plan["strength_days_per_week"])
    facts = _restart_facts(database, user_id, plan, _replan_day(plan, today), split.run_days)
    replan_from, last_day = date.fromisoformat(facts["restart_from"]), _last_day(database, plan)
    if replan_from == start:  # not started: her level is the plan's first week as planned, not an empty week before it
        facts["restart_rules"] = _restart_facts(database, user_id, plan, start, split.run_days)["restart_rules"]
    runs = _planned_runs_ahead(database, user_id, plan, replan_from)
    first_week = plan_week(start, replan_from)
    weeks = database.execute("SELECT week, title, phase, deload, focus FROM plan_weeks WHERE plan_id = ? AND week >= ?"
                             " ORDER BY week", (plan["id"], first_week))
    strength_until = last_day + timedelta(days=max(GOAL_SHIFT_DAYS) + 1)
    rules = facts["restart_rules"]
    situation = {
        "today": today.isoformat(),
        "plan_start_date": plan["start_date"],
        "replan_from": replan_from.isoformat(),
        "first_week": first_week,
        "last_day": last_day.isoformat(),
        "target_date": plan["target_date"],
        "allowed_goal_shift_days": facts["allowed_goal_shift_days"],
        "progression": {"name": progression, "max_run_min": max_run_min},
        "previous_progression": {"name": plan["progression"], "max_run_min": plan["max_run_min"]},
        "this_week": {key: rules[key] for key in ("week_total_min", "week_total_run_min", "longest_run_min",
                                                  "longest_run_run_min")},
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
        "runs_before_replan": [{"date": run["date"], "session_type": "run"} for run in facts["runs_before_restart"]],
        "heart_rate": read_heart_rate(database, user_id),
        "recovery": summarise_recovery(read_daily_signals(
            database, user_id, today - timedelta(days=RECOVERY_WINDOW_DAYS - 1), today), today),
    }
    return situation, [row["id"] for row in runs]


def _save_statements(database: Database, user_id: str, plan: dict, pace_change_id: str, change: dict,
                     situation: dict, workout_ids: list[str], reply: dict, now: datetime) -> list[tuple[str, tuple]]:
    """The checked re-plan as one all-or-nothing batch: rolled back when the plan already changed today, when a run
    it replaces is no longer planned, or when a strength day she added meanwhile clashes with a new run."""
    from backend.plan_adjustment import _strength_clash_guard, not_adjusted_tonight_guard
    from backend.workout_steps import heart_rate_bands, read_heart_rate

    adjustment_id, stamp = str(uuid.uuid4()), utc_stamp(now)
    bands = heart_rate_bands(read_heart_rate(database, user_id))
    statements = [not_adjusted_tonight_guard(user_id, now),
                  *replace_all_or_fail(workout_ids, adjustment_id, user_id, plan["id"], "reschedule", _REASON, stamp,
                                       used_ai=True)]
    statements += [planner_workout_insert(workout, user_id, plan["id"], adjustment_id, stamp, bands)
                   for workout in reply["workouts"]]
    # Upserts: a plan built before week names has no rows to update.
    statements += [("INSERT INTO plan_weeks (plan_id, week, title, phase, deload, focus) VALUES (?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT (plan_id, week) DO UPDATE SET title = excluded.title, phase = excluded.phase,"
                    " deload = excluded.deload, focus = excluded.focus",
                    (plan["id"], week["week"], week["title"], week["phase"], int(week["deload"]), week["focus"]))
                   for week in reply["weeks"]]
    statements.append(("UPDATE plans SET progression = ?, max_run_min = ? WHERE id = ?",
                       (change["progression"], change["max_run_min"], plan["id"])))
    shift = reply["goal_shift_days"]
    if shift:
        new_target = (date.fromisoformat(situation["last_day"]) + timedelta(days=shift)).isoformat()
        statements.append(move_goal_date_statement(plan["id"], shift // 7, new_target))
    # In the same transaction as the adjustment: this link is how "already changed today" sees a pace change.
    statements.append(("UPDATE pace_changes SET adjustment_id = ?, goal_shift_days = ?, updated_at = ? WHERE id = ?",
                       (adjustment_id, shift, stamp, pace_change_id)))
    run_days = sorted({w["date"] for w in reply["workouts"]})
    guard = _strength_clash_guard(user_id, plan["id"], run_days, situation["strength_days"])
    # Seen: her added runs from next Monday, and those just before it (in `runs_before_replan`, which holds them too).
    seen = situation["added_run_dates"] + [run["date"] for run in situation["runs_before_replan"]]
    return statements + ([guard] if guard else []) + ([_added_run_guard(user_id, plan["id"], run_days, seen)]
                                                      if run_days else [])


def _added_run_guard(user_id: str, plan_id: str, run_days: list[str], seen: list[str]) -> tuple[str, tuple]:
    """A statement that fails its batch when a run she added (`plan_id` NULL, planned) that the coach didn't see
    (`seen`: its added-run dates) is on one of `run_days` or the day either side (two runs a day, or three run days in
    a row): it inserts an adjustment with no `kind`, which the NOT NULL constraint refuses. Added runs are outside
    the one-live-workout-per-day index, so nothing else catches one."""
    near = sorted({(date.fromisoformat(day) + timedelta(days=offset)).isoformat()
                   for day in run_days for offset in (-1, 0, 1)} - set(seen))
    return ("INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
            " SELECT ?, ?, ?, NULL, NULL, '', 0, '' WHERE EXISTS (SELECT 1 FROM workouts WHERE user_id = ?"
            f" AND plan_id IS NULL AND status = 'planned' AND scheduled_date IN ({', '.join('?' * len(near))}))",
            (str(uuid.uuid4()), user_id, plan_id, user_id, *near))


def _summary(situation: dict, reply: dict) -> dict:
    """This week's and the first re-planned week's planned running minutes, the goal shift and any new goal date."""
    first_week = situation["first_week"]
    after_s = sum(run_seconds(w) for w in reply["workouts"] if w["week"] == first_week)
    shift = reply["goal_shift_days"]
    summary = {"fromDate": situation["replan_from"],
               "before": {"weekRunMin": situation["this_week"]["week_total_run_min"]},
               "after": {"weekRunMin": round(after_s / 60)}, "goalShiftDays": shift}
    if shift and situation["target_date"]:
        summary["newTargetDate"] = (date.fromisoformat(situation["last_day"]) + timedelta(days=shift)).isoformat()
    return summary


def run_pace_change(database: Database, secrets: dict, pace_change_id: str, today: date, client=None) -> None:
    """The worker: ask the coach for the weeks ahead at the new pace, save its checked re-plan and update the watch.

    Asks nothing when it's no longer running or already claimed (AWS may deliver the event twice), and fails the pace
    change when the plan already changed today or the active plan isn't the one it started on. A planner failure, a
    pause or an edit of hers while the coach answered saves nothing. A COROS failure still ends done: the change is
    saved and the nightly check updates the watch. Output is fixed text plus the id.
    """
    from backend.account_logins import user_credentials
    from backend.calendar_sync import sync_calendar
    from backend.plan_adjustment import PAUSED_MEANWHILE_REASON, SAVE_CONFLICT_REASON, adjusted_tonight
    from backend.workout_planners.claude import ask_claude

    def now() -> datetime:
        return datetime.now(timezone.utc)

    label = f"pace change {pace_change_id}"

    def fail(why: str) -> None:
        finish_pace_change(database, pace_change_id, "failed", now())
        print(f"{label}: {why}", file=sys.stderr)

    rows = database.execute(
        "UPDATE pace_changes SET claimed_at = ?, updated_at = ? WHERE id = ? AND status = 'running'"
        " AND claimed_at IS NULL RETURNING user_id, plan_id, progression, max_run_min",
        (utc_stamp(now()), utc_stamp(now()), pace_change_id))
    if not rows:
        print(f"{label}: not running or already claimed; nothing was asked", file=sys.stderr)
        return
    change = rows[0]
    user_id = change["user_id"]
    plan = read_active_plan(database, user_id)
    if adjusted_tonight(database, user_id, now()) or plan is None or plan["id"] != change["plan_id"]:
        return fail("the plan changed since it started; nothing was asked")
    saved = False
    try:
        situation, workout_ids = build_pace_situation(database, user_id, plan, today, change["progression"],
                                                      change["max_run_min"])
        secrets = user_credentials(database, secrets, user_id)  # her stored logins, never the secret's
        result = ask_claude(secrets, lambda planner: planner.change_pace(situation), client)
        if not result["ok"]:
            return fail(f"failed (planner {result['status']}); nothing was saved")
        reply = result["plan"]
        if adjusted_tonight(database, user_id, now()):  # the nightly check or a check-in saved meanwhile
            return fail(f"{SAVE_CONFLICT_REASON}; nothing was saved")
        if read_active_plan(database, user_id) is None:
            return fail(f"{PAUSED_MEANWHILE_REASON}; nothing was saved")
        statements = _save_statements(database, user_id, plan, pace_change_id, change, situation, workout_ids, reply,
                                      now())
        try:  # one transaction: the runs, the week names, the pace and the goal date
            database.batch(statements)
        except (sqlite3.IntegrityError, TursoSqlError):  # her edit meanwhile, or another coach change today
            return fail(f"{SAVE_CONFLICT_REASON}; nothing was saved")
        saved = True
        database.execute("UPDATE pace_changes SET summary_json = ? WHERE id = ?",
                         (json.dumps(_summary(situation, reply)), pace_change_id))
    except Exception as error:  # the type only: a message could hold account details
        if not saved:
            return fail(f"failed ({type(error).__name__}); nothing was saved")
        print(f"{label}: the change is saved, but its summary wasn't ({type(error).__name__})", file=sys.stderr)
    try:
        sync_calendar(database, secrets, user_id, today)
    except Exception as error:
        print(f"{label}: COROS sync failed ({type(error).__name__}); the nightly check updates the watch",
              file=sys.stderr)
    finish_pace_change(database, pace_change_id, "done", now())
    print(f"{label}: done")
