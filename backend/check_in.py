"""The missed-runs check-in: after `CHECK_IN_THRESHOLD` missed runs in a row, the app asks her why and offers a re-plan.

Misses are counted from the nightly check's saved results, newest first before today: a done run ends the count
(a run outside the plan too), skipped runs and past runs still planned (a failed night) are passed over, and only
misses after the last check-in (dismissed or not, a failed or stopped one aside) count. "I'm fine" saves a dismissal. "Adjust my plan" records a running
check-in (`start_check_in`); the plan-build Lambda then asks the coach with her reason (`run_check_in`), saves the
checked change as a `check_in` adjustment (with any restart weeks, moving the rest of the plan and its goal date
later by whole weeks; the weeks added at the end get her strength days) and updates the watch. That doesn't stop that night's coach: the nightly check still
asks it on a Sunday and sees the changed plan. A check-in can't start or save once the plan changed that day.

Her reason is health data: only the worker reads it, it goes to the coach only, never into a reply or a log.
Light imports at the top (the app server's cold start); the worker's COROS and Claude code loads inside it.
"""

import json
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

from backend import coach_limits, plan_generation_runs
from backend.db import Database
from backend.plan_generation_runs import STALE_AFTER, fail_stale_runs, utc_stamp
from backend.plan_overview import coach_job_refusal, last_plan_day, read_coach_state
from backend.planned_workouts import (
    EASY_SESSION_TYPES, adjustment_insert, move_goal_date_statement, plan_week, planner_workout_insert,
    read_active_plan, read_ad_hoc_workouts, read_day_workouts, read_plan_workouts, shift_planned_workouts_statements,
)
from backend.strength_schedule import added_weeks_strength_statements
from backend.workout_steps import heart_rate_bands, read_heart_rate

CHECK_IN_THRESHOLD = 2
REASONS = ("busy", "low-energy", "injury")


def _missed_runs(database: Database, user_id: str, plan_id: str, before: date, now: datetime,
                 exclude_id: str | None = None) -> list[dict]:
    """The missed runs in a row before `before`, newest first, after the last check-in (other than `exclude_id`) and
    the last run she did outside the plan. A check-in still running past `STALE_AFTER` has stopped: it doesn't count."""
    [last] = database.execute(
        "SELECT max(missed_through) AS through FROM check_ins WHERE user_id = ? AND plan_id = ?"
        " AND status != 'failed' AND NOT (status = 'running' AND created_at < ?) AND id IS NOT ?",
        (user_id, plan_id, utc_stamp(now - STALE_AFTER), exclude_id),
    )
    last_day = (before - timedelta(days=1)).isoformat()
    first = (date.fromisoformat(last["through"]) + timedelta(days=1)).isoformat() if last["through"] else "0001-01-01"
    done_outside = [row["scheduled_date"] for row in read_ad_hoc_workouts(database, user_id, first, last_day)
                    if row["status"] == "done"]
    if done_outside:
        first = (date.fromisoformat(max(done_outside)) + timedelta(days=1)).isoformat()
    missed = []
    for row in reversed(read_plan_workouts(database, user_id, plan_id, first, last_day)):
        if row["status"] == "done":
            break
        if row["status"] == "missed":
            missed.append(row)
    return missed


def check_in_state(database: Database, user_id: str, today: date, now: datetime) -> dict | None:
    """{due, missedInARow} for her active plan, or None without one. Read-only."""
    plan = read_active_plan(database, user_id)
    if plan is None:
        return None
    count = len(_missed_runs(database, user_id, plan["id"], today, now))
    return {"due": count >= CHECK_IN_THRESHOLD, "missedInARow": count}


def _insert_statement(user_id: str, plan_id: str, status: str, reason: str | None, missed: list[dict],
                      now: datetime) -> tuple[str, tuple[str, tuple]]:
    """(id, the INSERT) for a check-in row; it writes nothing while a running one holds the one-running index."""
    stamp, check_in_id = utc_stamp(now), str(uuid.uuid4())
    return check_in_id, (
        "INSERT INTO check_ins (id, user_id, plan_id, status, reason, missed_through, missed_count, created_at,"
        " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        (check_in_id, user_id, plan_id, status, reason, missed[0]["scheduled_date"], len(missed), stamp, stamp),
    )


def dismiss_check_in(database: Database, user_id: str, today: date, now: datetime) -> dict | None:
    """"I'm fine": save a dismissal so these misses no longer count. A no-op when the check-in isn't due."""
    plan = read_active_plan(database, user_id)
    if plan is None:
        return None
    missed = _missed_runs(database, user_id, plan["id"], today, now)
    if len(missed) >= CHECK_IN_THRESHOLD:
        database.execute(*_insert_statement(user_id, plan["id"], "dismissed", None, missed, now)[1])
    return check_in_state(database, user_id, today, now)


def start_check_in(database: Database, user_id: str, reason: str, now: datetime, *,
                   limits_exempt: bool) -> tuple[str | None, str | None]:
    """Record a running check-in for the worker: (id, None), or (None, refusal) with nothing saved. Refusals:
    'running' (one already is), 'not_due', 'adjusted_tonight' (the plan already changed since Melbourne midnight),
    'plan_building' (a new plan is being built) and 'pace_change_running' (the coach is changing the plan's pace).
    Unless she's exempt, it claims its place in the same batch, last; raises `coach_limits.LimitReached`, nothing
    saved, when a limit stops it."""
    from backend.plan_adjustment import adjusted_tonight  # here: it loads COROS and Claude code

    fail_stale_runs(database, "check_ins", user_id, now)  # frees the one-running index for a new start
    state = read_coach_state(database, user_id, now)
    if coach_job_refusal(state["jobs"], ("check_in_running",)):
        return None, "running"
    plan = state["plan"]
    missed = _missed_runs(database, user_id, plan["id"], state["today"], now) if plan else []
    if len(missed) < CHECK_IN_THRESHOLD:
        return None, "not_due"
    if adjusted_tonight(database, user_id, now):
        return None, "adjusted_tonight"
    if code := coach_job_refusal(state["jobs"], ("plan_building", "pace_change_running")):
        return None, code
    check_in_id, insert = _insert_statement(user_id, plan["id"], "running", reason, missed, now)
    statements = [insert]
    if not limits_exempt:
        statements.append(coach_limits.claim_statement(user_id, "check_in", now, job_table="check_ins",
                                                       job_id=check_in_id)[1])
    statements.append(("SELECT id FROM check_ins WHERE id = ?", (check_in_id,)))
    # No row back: another start won the one-running index
    saved = (database.batch(statements) if limits_exempt
             else coach_limits.save_with_claim(database, statements, user_id, "check_in", now))
    return (check_in_id, None) if saved else (None, "running")


def check_in_running(database: Database, user_id: str, now: datetime) -> bool:
    """Whether a check-in re-plan is running; one past `STALE_AFTER` has stopped. Read-only (practice nights too)."""
    return plan_generation_runs.job_running(database, "check_ins", user_id, now)


def latest_check_in(database: Database, user_id: str, now: datetime) -> dict | None:
    """Her newest re-plan as {status, before?, after?}, or None before any. Never her reason."""
    fail_stale_runs(database, "check_ins", user_id, now)
    rows = database.execute(
        "SELECT status, summary_json FROM check_ins WHERE user_id = ? AND status != 'dismissed'"
        " ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (user_id,),
    )
    if not rows:
        return None
    summary = json.loads(rows[0]["summary_json"]) if rows[0]["summary_json"] else {}
    return {"status": rows[0]["status"], **summary}


def finish_check_in(database: Database, check_in_id: str, status: str, now: datetime) -> None:
    """End a running check-in; one already ended (e.g. marked stale) is left as it is."""
    plan_generation_runs.finish_job(database, "check_ins", check_in_id, status, now)


def _coming_week_runs(database: Database, user_id: str, plan_id: str, today: date) -> dict:
    """The planned runs from tomorrow to 7 days out, the dates the coach may change: {runs, easyRuns}. From saved
    rows, never the coach's text."""
    rows = [row for row in read_plan_workouts(database, user_id, plan_id, (today + timedelta(days=1)).isoformat(),
                                              (today + timedelta(days=7)).isoformat())
            if row["status"] == "planned"]
    return {"runs": len(rows), "easyRuns": sum(row["session_type"] in EASY_SESSION_TYPES for row in rows)}


def _goal_shift_statements(database: Database, user_id: str, plan: dict, restart_from: date, shift: int,
                           restart_workouts: list[dict], new_target: str, now: datetime) -> list[tuple[str, tuple]]:
    """Insert `shift` days of checked restart weeks at `restart_from` (a plan-week boundary): every planned run from
    there moves `shift` days later, each later week name moves with its week, the inserted weeks are named
    "Restart week", and the goal date and plan length move too, the weeks added at the end getting her strength days
    (`added_weeks_strength_statements`). Whole weeks only, so weekdays stay as they were."""
    assert shift > 0 and shift % 7 == 0  # only the checked 7 or 14 reach here
    weeks, stamp, adjustment_id = shift // 7, utc_stamp(now), str(uuid.uuid4())
    statements = [adjustment_insert(
        adjustment_id, user_id, plan["id"], "check_in", "reschedule",
        f"Restart {'week' if weeks == 1 else 'weeks'} added: the rest of the plan moved {shift} days later.", True,
        stamp)]
    shifted, shifted_dates = shift_planned_workouts_statements(
        database, user_id, plan["id"], restart_from.isoformat(), shift, adjustment_id, stamp, keep_off_skipped_days=True)
    statements += shifted  # old rows replaced before the restart runs land on their dates
    bands = heart_rate_bands(read_heart_rate(database, user_id))
    statements += [planner_workout_insert(workout, user_id, plan["id"], adjustment_id, stamp, bands)
                   for workout in restart_workouts]
    first_week = plan_week(date.fromisoformat(plan["start_date"]), restart_from)
    # One week at a time, highest first: a single UPDATE could hit the (plan_id, week) key partway through.
    later = database.execute("SELECT week FROM plan_weeks WHERE plan_id = ? AND week >= ? ORDER BY week DESC",
                             (plan["id"], first_week))
    statements += [("UPDATE plan_weeks SET week = week + ? WHERE plan_id = ? AND week = ?",
                    (weeks, plan["id"], row["week"])) for row in later]
    statements += [("INSERT INTO plan_weeks (plan_id, week, title) VALUES (?, ?, 'Restart week')",
                    (plan["id"], first_week + offset)) for offset in range(weeks)]
    statements.append(move_goal_date_statement(plan["id"], weeks, new_target))
    # Last, after the change's clash guards: the weeks added at the plan's end get her strength days a week. Its end
    # is its last run week's Sunday, read before the shift: a resumed plan's runs may go past its goal date.
    first_added = last_plan_day(database, plan) + timedelta(days=1)
    held = {date.fromisoformat(day) for day in [*shifted_dates, *(w["date"] for w in restart_workouts)]}
    return statements + added_weeks_strength_statements(database, user_id, plan, first_added,
                                                        first_added + timedelta(days=shift - 1), held, stamp)


def _todays_unplanned_runs(database: Database, coros, user_id: str, today: date, label: str):
    """Today's runs from outside a Cadence entry (Runna, the bare watch), as a comparison with no outcomes: tonight's
    22:00 check saves them, so until then only COROS knows them, and they count as run days. Today's own planned or
    done runs are held already (`week_so_far` runs through today). A failed read gives none and prints one line:
    a COROS blip mustn't fail the check-in she asked for (her saved days still hold the rules)."""
    from backend.workout_comparison import DayComparison, compare_day_with_coros

    try:
        extras = compare_day_with_coros(coros, read_day_workouts(database, user_id, today.isoformat()), today).extras
    except Exception as error:  # the type only: a message could hold account details
        print(f"{label}: today's COROS runs unread ({type(error).__name__}); asked without them", file=sys.stderr)
        extras = []
    return DayComparison([], extras)


def run_check_in(database: Database, secrets: dict, check_in_id: str, today: date, client=None,
                 start_strength_fill=None) -> None:
    """The worker: ask the coach with her reason, save its checked change and update the watch
    (`plan_generation_runs.run_coach_job`'s shared steps). Output is fixed text plus the id, never her reason."""
    from backend.coros_client import CorosSession
    from backend.plan_adjustment import adjustment_statements, adjusted_tonight, build_situation, plan_changed_meanwhile

    label = f"check-in {check_in_id}"
    saved: dict = {}  # what the save step leaves for the summary: the coming week before, the shift, the new goal date

    def prepare(row: dict, plan: dict, logins: dict):
        start = date.fromisoformat(plan["start_date"])
        missed = _missed_runs(database, row["user_id"], plan["id"],
                              date.fromisoformat(row["missed_through"]) + timedelta(days=1), _now(),
                              exclude_id=check_in_id)
        coros = CorosSession(logins)
        today_runs = _todays_unplanned_runs(database, coros, row["user_id"], today, label)
        situation = build_situation(database, row["user_id"], today, today_runs, check_in={
            "reason": row["reason"],
            "missed_in_a_row": len(missed),
            "missed_runs": [{"date": run["scheduled_date"], "week": plan_week(start, date.fromisoformat(run["scheduled_date"])),
                             "session_type": run["session_type"] or run["type"]} for run in missed],
        })
        return situation, coros

    def restart_dates(reply: dict) -> list[str]:
        # Restart runs get the in-save strength check too; the shifted later runs rely on the situation's checks and
        # on `check_in_running` refusing strength-day changes while the check-in runs.
        return sorted({workout["date"] for workout in reply["restart_workouts"]}) if reply["goal_shift_days"] else []

    def statements(row: dict, plan: dict, situation: dict, reply: dict) -> list[tuple[str, tuple]]:
        user_id, shift = row["user_id"], reply["goal_shift_days"]
        saved.update(before=_coming_week_runs(database, user_id, plan["id"], today), shift=shift, new_target=None)
        # Every change answers the misses, whatever kind the coach named.
        batch = adjustment_statements(
            database, user_id, plan["id"], dict(reply, changes=[dict(change, kind="missed") for change in reply["changes"]]),
            _now(), today.isoformat(), situation["strength_days"], source="check_in", extra_run_days=restart_dates(reply))
        if shift:
            saved["new_target"] = (date.fromisoformat(plan["target_date"]) + timedelta(days=shift)).isoformat()
            batch += _goal_shift_statements(database, user_id, plan, date.fromisoformat(
                situation["check_in"]["restart_from"]), shift, reply["restart_workouts"], saved["new_target"], _now())
        return batch

    def is_conflict(row: dict, plan: dict, situation: dict, reply: dict) -> bool:
        # The nightly check saved after the re-check, or her edit meanwhile (a skip, move or strength day).
        return adjusted_tonight(database, row["user_id"], _now()) or plan_changed_meanwhile(
            database, row["user_id"], plan["id"], reply["changes"], today.isoformat(), situation, restart_dates(reply))

    def after_save(row: dict, plan: dict, situation: dict, reply: dict) -> None:
        summary = {"before": saved["before"], "after": _coming_week_runs(database, row["user_id"], plan["id"], today),
                   "goalShiftDays": saved["shift"]}
        if saved["new_target"]:
            summary["newTargetDate"] = saved["new_target"]
        database.execute("UPDATE check_ins SET summary_json = ?, goal_shift_days = ? WHERE id = ?",
                         (json.dumps(summary), saved["shift"], check_in_id))

    plan_generation_runs.run_coach_job(
        database, secrets, "check_ins", check_in_id, "user_id, plan_id, reason, missed_through", label, today, client,
        plan_generation_runs.CoachJobSteps(
            prepare=prepare, ask=lambda planner, situation: planner.check_in(situation), reply_key="adjustment",
            statements=statements, is_conflict=is_conflict, after_save=after_save),
        start_strength_fill=start_strength_fill)


def _now() -> datetime:
    return datetime.now(timezone.utc)
