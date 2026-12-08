"""The missed-runs check-in: after `CHECK_IN_THRESHOLD` missed runs in a row, the app asks her why and offers a re-plan.

Misses are counted from the nightly check's saved results, newest first before today: a done run ends the count
(a run outside the plan too), skipped runs and past runs still planned (a failed night) are passed over, and only
misses after the last check-in (dismissed or not, a failed or stopped one aside) count. "I'm fine" saves a dismissal. "Adjust my plan" records a running
check-in (`start_check_in`); the plan-build Lambda then asks the coach with her reason (`run_check_in`), saves the
checked change as a `check_in` adjustment (with any restart weeks, moving the rest of the plan and its goal date
later by whole weeks) and updates the watch. That doesn't stop that night's coach: the nightly check still
asks it when the night is flagged and sees the changed plan. A check-in can't start or save once the plan changed that day.

Her reason is health data: only the worker reads it, it goes to the coach only, never into a reply or a log.
Light imports at the top (the app server's cold start); the worker's COROS and Claude code loads inside it.
"""

import json
import sqlite3
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

from backend import plan_generation_runs
from backend.db import Database, TursoSqlError
from backend.plan_generation_runs import STALE_AFTER, fail_stale_runs, utc_stamp
from backend.planned_workouts import (
    EASY_SESSION_TYPES, adjustment_insert, plan_week, planner_workout_insert, read_active_plan, read_ad_hoc_workouts,
    read_day_workouts, read_plan_workouts, shift_planned_workouts_statements,
)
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


def _insert(database: Database, user_id: str, plan_id: str, status: str, reason: str | None, missed: list[dict],
            now: datetime) -> str:
    check_in_id, stamp = str(uuid.uuid4()), utc_stamp(now)
    database.execute(
        "INSERT INTO check_ins (id, user_id, plan_id, status, reason, missed_through, missed_count, created_at,"
        " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        (check_in_id, user_id, plan_id, status, reason, missed[0]["scheduled_date"], len(missed), stamp, stamp),
    )
    return check_in_id


def dismiss_check_in(database: Database, user_id: str, today: date, now: datetime) -> dict | None:
    """"I'm fine": save a dismissal so these misses no longer count. A no-op when the check-in isn't due."""
    plan = read_active_plan(database, user_id)
    if plan is None:
        return None
    missed = _missed_runs(database, user_id, plan["id"], today, now)
    if len(missed) >= CHECK_IN_THRESHOLD:
        _insert(database, user_id, plan["id"], "dismissed", None, missed, now)
    return check_in_state(database, user_id, today, now)


def start_check_in(database: Database, user_id: str, reason: str, today: date,
                   now: datetime) -> tuple[str | None, str | None]:
    """Record a running check-in for the worker: (id, None), or (None, refusal) with nothing saved. Refusals:
    'running' (one already is), 'not_due', 'adjusted_tonight' (the plan already changed since Melbourne midnight)
    and 'plan_building' (a new plan is being built)."""
    from backend.plan_adjustment import adjusted_tonight  # here: it loads COROS and Claude code

    fail_stale_runs(database, "check_ins", user_id, now)  # frees the one-running index for a new start
    if check_in_running(database, user_id, now):
        return None, "running"
    plan = read_active_plan(database, user_id)
    missed = _missed_runs(database, user_id, plan["id"], today, now) if plan else []
    if len(missed) < CHECK_IN_THRESHOLD:
        return None, "not_due"
    if adjusted_tonight(database, user_id, now):
        return None, "adjusted_tonight"
    if plan_generation_runs.build_running(database, user_id, now):
        return None, "plan_building"
    check_in_id = _insert(database, user_id, plan["id"], "running", reason, missed, now)
    if not database.execute("SELECT id FROM check_ins WHERE id = ?", (check_in_id,)):
        return None, "running"  # another start won the one-running index
    return check_in_id, None


def check_in_running(database: Database, user_id: str, now: datetime) -> bool:
    """Whether a check-in re-plan is running; one past `STALE_AFTER` has stopped. Read-only (practice nights too)."""
    return bool(database.execute(
        "SELECT id FROM check_ins WHERE user_id = ? AND status = 'running' AND created_at >= ?",
        (user_id, utc_stamp(now - STALE_AFTER))))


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
    database.execute("UPDATE check_ins SET status = ?, updated_at = ? WHERE id = ? AND status = 'running'",
                     (status, utc_stamp(now), check_in_id))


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
    "Restart week", and the goal date and plan length move too. Whole weeks only, so weekdays stay as they were."""
    assert shift > 0 and shift % 7 == 0  # only the checked 7 or 14 reach here
    weeks, stamp, adjustment_id = shift // 7, utc_stamp(now), str(uuid.uuid4())
    statements = [adjustment_insert(
        adjustment_id, user_id, plan["id"], "check_in", "reschedule",
        f"Restart {'week' if weeks == 1 else 'weeks'} added: the rest of the plan moved {shift} days later.", True,
        stamp)]
    shifted, _ = shift_planned_workouts_statements(database, user_id, plan["id"], restart_from.isoformat(), shift,
                                                   adjustment_id, stamp, keep_off_skipped_days=True)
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
    statements.append(("UPDATE plans SET target_date = ?, weeks_total = weeks_total + ? WHERE id = ?",
                       (new_target, weeks, plan["id"])))
    return statements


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


def run_check_in(database: Database, secrets: dict, check_in_id: str, today: date, client=None) -> None:
    """The worker: ask the coach with her reason, save its checked change and update the watch.

    Asks nothing when it's no longer running or already claimed (AWS may deliver the event twice), and fails the
    check-in when the plan already changed tonight or the active plan isn't the one she checked in on. A planner
    failure saves nothing. A COROS failure still ends done: the change is saved and the nightly check updates the
    watch. Output is fixed text plus the id, never her reason.
    """
    from backend.account_logins import user_credentials
    from backend.calendar_sync import sync_calendar
    from backend.coros_client import CorosSession
    from backend.plan_adjustment import (
        _plan_changed_meanwhile, adjusted_tonight, adjustment_statements, build_situation, not_adjusted_tonight_guard,
        strength_clash_guard,
    )
    from backend.workout_planners.claude import ask_claude

    def now() -> datetime:
        return datetime.now(timezone.utc)

    label = f"check-in {check_in_id}"
    rows = database.execute(
        "UPDATE check_ins SET claimed_at = ?, updated_at = ? WHERE id = ? AND status = 'running' AND claimed_at IS NULL"
        " RETURNING user_id, plan_id, reason, missed_through",
        (utc_stamp(now()), utc_stamp(now()), check_in_id))
    if not rows:
        print(f"{label}: not running or already claimed; nothing was asked", file=sys.stderr)
        return
    row = rows[0]
    user_id = row["user_id"]
    plan = read_active_plan(database, user_id)
    if adjusted_tonight(database, user_id, now()) or plan is None or plan["id"] != row["plan_id"]:
        finish_check_in(database, check_in_id, "failed", now())
        print(f"{label}: the plan changed since it started; nothing was asked", file=sys.stderr)
        return
    saved = False
    try:
        start = date.fromisoformat(plan["start_date"])
        missed = _missed_runs(database, user_id, plan["id"], date.fromisoformat(row["missed_through"]) + timedelta(days=1),
                              now(), exclude_id=check_in_id)
        secrets = user_credentials(database, secrets, user_id)  # her stored logins, never the secret's
        coros = CorosSession(secrets)
        today_runs = _todays_unplanned_runs(database, coros, user_id, today, label)
        situation = build_situation(database, user_id, today, today_runs, check_in={
            "reason": row["reason"],
            "missed_in_a_row": len(missed),
            "missed_runs": [{"date": run["scheduled_date"], "week": plan_week(start, date.fromisoformat(run["scheduled_date"])),
                             "session_type": run["session_type"] or run["type"]} for run in missed],
        })
        result = ask_claude(secrets, lambda planner: planner.check_in(situation), client)
        if not result["ok"]:
            finish_check_in(database, check_in_id, "failed", now())
            print(f"{label}: failed (planner {result['status']}); nothing was saved", file=sys.stderr)
            return
        reply = result["adjustment"]
        if adjusted_tonight(database, user_id, now()):  # the nightly check saved while the coach answered
            finish_check_in(database, check_in_id, "failed", now())
            print(f"{label}: the plan changed while the coach answered; nothing was saved", file=sys.stderr)
            return
        if read_active_plan(database, user_id) is None:  # she paused while the coach answered
            finish_check_in(database, check_in_id, "failed", now())
            print(f"{label}: the plan was paused while the coach answered; nothing was saved", file=sys.stderr)
            return
        before = _coming_week_runs(database, user_id, plan["id"], today)
        # Every change answers the misses, whatever kind the coach named.
        statements = adjustment_statements(
            database, user_id, plan["id"], dict(reply, changes=[dict(change, kind="missed") for change in reply["changes"]]),
            now(), today.isoformat(), situation["strength_days"], source="check_in")
        shift = reply["goal_shift_days"]
        new_target = None
        restart_dates = sorted({workout["date"] for workout in reply["restart_workouts"]}) if shift else []
        if shift:
            new_target = (date.fromisoformat(plan["target_date"]) + timedelta(days=shift)).isoformat()
            statements += _goal_shift_statements(database, user_id, plan, date.fromisoformat(
                situation["check_in"]["restart_from"]), shift, reply["restart_workouts"], new_target, now())
            # Restart runs get the in-save strength check; the shifted later runs rely on the situation's checks and
            # on `check_in_running` refusing strength-day changes while the check-in runs.
            guard = strength_clash_guard(user_id, plan["id"], restart_dates, situation["strength_days"])
            if guard:
                statements.append(guard)
        if statements:
            try:  # one transaction: the change, the shift and the new goal date
                database.batch([not_adjusted_tonight_guard(user_id, now()), *statements])
            except (sqlite3.IntegrityError, TursoSqlError):
                # The nightly check saved after the re-check, or her edit meanwhile (a skip, move or strength day).
                if not (adjusted_tonight(database, user_id, now()) or _plan_changed_meanwhile(
                        database, user_id, plan["id"],
                        reply["changes"] + [{"action": "add", "workout_id": None, "date": day} for day in restart_dates],
                        today.isoformat(), [item["workout_id"] for item in situation["upcoming"]],
                        situation["strength_days"])):
                    raise
                finish_check_in(database, check_in_id, "failed", now())
                print(f"{label}: the plan changed while the coach answered; nothing was saved", file=sys.stderr)
                return
            saved = True
        summary = {"before": before, "after": _coming_week_runs(database, user_id, plan["id"], today),
                   "goalShiftDays": shift}
        if new_target:
            summary["newTargetDate"] = new_target
        database.execute("UPDATE check_ins SET summary_json = ?, goal_shift_days = ? WHERE id = ?",
                         (json.dumps(summary), shift, check_in_id))
    except Exception as error:  # the type only: a message could hold account details
        if not saved:
            finish_check_in(database, check_in_id, "failed", now())
            print(f"{label}: failed ({type(error).__name__}); nothing was saved", file=sys.stderr)
            return
        # The change is saved, so the check-in is done (its misses are used up); only the before/after is missing.
        print(f"{label}: the change is saved, but its summary wasn't ({type(error).__name__})", file=sys.stderr)
    try:
        sync_calendar(database, secrets, user_id, today, coros=coros)
    except Exception as error:
        print(f"{label}: COROS sync failed ({type(error).__name__}); the nightly check updates the watch",
              file=sys.stderr)
    finish_check_in(database, check_in_id, "done", now())
    print(f"{label}: done")
