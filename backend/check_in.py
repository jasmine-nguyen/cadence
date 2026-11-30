"""The missed-runs check-in: after `CHECK_IN_THRESHOLD` missed runs in a row, the app asks her why and offers a re-plan.

Misses are counted from the nightly check's saved results, newest first before today: a done run ends the count,
skipped runs and past runs still planned (a failed night) are passed over, and only misses after the last check-in
(dismissed or not, a failed one aside) count. "I'm fine" saves a dismissal. "Adjust my plan" records a running
check-in (`start_check_in`); the plan-build Lambda then asks the coach with her reason (`run_check_in`), saves the
checked change as a `check_in` adjustment and updates the watch. That counts as the night's change: the nightly
check doesn't ask the coach again that night.

Her reason is health data: only the worker reads it, it goes to the coach only, never into a reply or a log.
Light imports at the top (the app server's cold start); the worker's COROS and Claude code loads inside it.
"""

import json
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

from backend import plan_generation_runs
from backend.db import Database
from backend.plan_generation_runs import STALE_AFTER, utc_stamp
from backend.planned_workouts import plan_week, read_plan_workouts

CHECK_IN_THRESHOLD = 2
REASONS = ("busy", "low-energy", "injury")
EASY_SESSION_TYPES = ("easy_run", "walk_run", "long_easy_run")


def _plan(database: Database, user_id: str) -> dict | None:
    """Her active plan (id, start_date), or None: a paused plan never brings up a check-in."""
    rows = database.execute("SELECT id, start_date FROM plans WHERE user_id = ? AND status = 'active'", (user_id,))
    return rows[0] if rows else None


def _fail_stale(database: Database, user_id: str, now: datetime) -> None:
    """A check-in still running after `STALE_AFTER` failed: the worker Lambda has stopped."""
    database.execute(
        "UPDATE check_ins SET status = 'failed', updated_at = ? WHERE user_id = ? AND status = 'running'"
        " AND created_at < ?",
        (utc_stamp(now), user_id, utc_stamp(now - STALE_AFTER)),
    )


def _missed_runs(database: Database, user_id: str, plan_id: str, before: date,
                 exclude_id: str | None = None) -> list[dict]:
    """The missed runs in a row before `before`, newest first, after the last check-in (other than `exclude_id`)."""
    [last] = database.execute(
        "SELECT max(missed_through) AS through FROM check_ins WHERE user_id = ? AND plan_id = ?"
        " AND status != 'failed' AND id IS NOT ?",
        (user_id, plan_id, exclude_id),
    )
    first = (date.fromisoformat(last["through"]) + timedelta(days=1)).isoformat() if last["through"] else "0001-01-01"
    missed = []
    for row in reversed(read_plan_workouts(database, user_id, plan_id, first, (before - timedelta(days=1)).isoformat())):
        if row["status"] == "done":
            break
        if row["status"] == "missed":
            missed.append(row)
    return missed


def _state(count: int) -> dict:
    return {"due": count >= CHECK_IN_THRESHOLD, "missedInARow": count}


def check_in_state(database: Database, user_id: str, today: date) -> dict | None:
    """{due, missedInARow} for her active plan, or None without one."""
    plan = _plan(database, user_id)
    return _state(len(_missed_runs(database, user_id, plan["id"], today))) if plan else None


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
    plan = _plan(database, user_id)
    if plan is None:
        return None
    missed = _missed_runs(database, user_id, plan["id"], today)
    if len(missed) >= CHECK_IN_THRESHOLD:
        _insert(database, user_id, plan["id"], "dismissed", None, missed, now)
    return check_in_state(database, user_id, today)


def _running(database: Database, user_id: str) -> bool:
    return bool(database.execute("SELECT id FROM check_ins WHERE user_id = ? AND status = 'running'", (user_id,)))


def start_check_in(database: Database, user_id: str, reason: str, today: date,
                   now: datetime) -> tuple[str | None, str | None]:
    """Record a running check-in for the worker: (id, None), or (None, refusal) with nothing saved. Refusals:
    'running' (one already is), 'not_due', 'adjusted_tonight' (the plan already changed since Melbourne midnight)
    and 'plan_building' (a new plan is being built)."""
    from backend.plan_adjustment import adjusted_tonight  # here: it loads COROS and Claude code

    _fail_stale(database, user_id, now)
    if _running(database, user_id):
        return None, "running"
    plan = _plan(database, user_id)
    missed = _missed_runs(database, user_id, plan["id"], today) if plan else []
    if len(missed) < CHECK_IN_THRESHOLD:
        return None, "not_due"
    if adjusted_tonight(database, user_id, now):
        return None, "adjusted_tonight"
    build = plan_generation_runs.latest_run(database, user_id, now)
    if build and build["status"] == "running":
        return None, "plan_building"
    check_in_id = _insert(database, user_id, plan["id"], "running", reason, missed, now)
    if not database.execute("SELECT id FROM check_ins WHERE id = ?", (check_in_id,)):
        return None, "running"  # another start won the one-running index
    return check_in_id, None


def check_in_running(database: Database, user_id: str, now: datetime) -> bool:
    """Whether a check-in re-plan is running (a stale one is failed first)."""
    _fail_stale(database, user_id, now)
    return _running(database, user_id)


def latest_check_in(database: Database, user_id: str, now: datetime) -> dict | None:
    """Her newest re-plan as {status, before?, after?}, or None before any. Never her reason."""
    _fail_stale(database, user_id, now)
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
    database.execute("UPDATE check_ins SET status = ?, updated_at = ? WHERE id = ?",
                     (status, utc_stamp(now), check_in_id))


def _week_runs(database: Database, user_id: str, plan: dict, today: date) -> dict:
    """This plan week's runs she still has or did: {runs, easyRuns}. From saved rows, never the coach's text."""
    start = date.fromisoformat(plan["start_date"])
    first = start + timedelta(weeks=plan_week(start, today) - 1)
    rows = [row for row in read_plan_workouts(database, user_id, plan["id"], first.isoformat(),
                                              (first + timedelta(days=6)).isoformat())
            if row["status"] in ("planned", "done")]
    return {"runs": len(rows), "easyRuns": sum(row["session_type"] in EASY_SESSION_TYPES for row in rows)}


def run_check_in(database: Database, secrets: dict, check_in_id: str, today: date, client=None) -> None:
    """The worker: ask the coach with her reason, save its checked change and update the watch.

    Asks nothing (and fails the check-in) when it's no longer running, the plan already changed tonight or the
    active plan isn't the one she checked in on. A planner failure saves nothing. A COROS failure still ends done:
    the change is saved and the nightly check updates the watch. Output is fixed text plus the id, never her reason.
    """
    from backend.calendar_sync import sync_calendar
    from backend.coros_client import CorosSession
    from backend.plan_adjustment import apply_adjustment, build_situation, planner_skip_reason
    from backend.workout_comparison import DayComparison
    from backend.workout_planners.claude import ask_claude

    def now() -> datetime:
        return datetime.now(timezone.utc)

    label = f"check-in {check_in_id}"
    rows = database.execute(
        "SELECT user_id, plan_id, reason, missed_through FROM check_ins WHERE id = ? AND status = 'running'",
        (check_in_id,))
    if not rows:
        print(f"{label}: not running; nothing was asked", file=sys.stderr)
        return
    row = rows[0]
    user_id = row["user_id"]
    plan = _plan(database, user_id)
    if planner_skip_reason(database, user_id, now()) or plan is None or plan["id"] != row["plan_id"]:
        finish_check_in(database, check_in_id, "failed", now())
        print(f"{label}: the plan changed since it started; nothing was asked", file=sys.stderr)
        return
    try:
        start = date.fromisoformat(plan["start_date"])
        missed = _missed_runs(database, user_id, plan["id"], date.fromisoformat(row["missed_through"]) + timedelta(days=1),
                              exclude_id=check_in_id)
        coros = CorosSession(secrets)
        situation = build_situation(database, user_id, today, DayComparison([], []), coros, check_in={
            "reason": row["reason"],
            "missed_in_a_row": len(missed),
            "missed_runs": [{"date": run["scheduled_date"], "week": plan_week(start, date.fromisoformat(run["scheduled_date"])),
                             "session_type": run["session_type"] or run["type"]} for run in missed],
            "allowed_goal_shift_days": [0],
        })
        result = ask_claude(secrets, lambda planner: planner.check_in(situation), client)
        if not result["ok"]:
            finish_check_in(database, check_in_id, "failed", now())
            print(f"{label}: failed (planner {result['status']}); nothing was saved", file=sys.stderr)
            return
        reply = result["adjustment"]
        before = _week_runs(database, user_id, plan, today)
        # Every change answers the misses, whatever kind the coach named.
        apply_adjustment(database, user_id, plan["id"],
                         dict(reply, changes=[dict(change, kind="missed") for change in reply["changes"]]),
                         now(), source="check_in")
        summary = {"before": before, "after": _week_runs(database, user_id, plan, today)}
        database.execute("UPDATE check_ins SET summary_json = ?, goal_shift_days = 0 WHERE id = ?",
                         (json.dumps(summary), check_in_id))
    except Exception as error:  # the type only: a message could hold account details
        finish_check_in(database, check_in_id, "failed", now())
        print(f"{label}: failed ({type(error).__name__}); nothing was saved", file=sys.stderr)
        return
    try:
        sync_calendar(database, secrets, user_id, today, coros=coros)
    except Exception as error:
        print(f"{label}: COROS sync failed ({type(error).__name__}); the nightly check updates the watch",
              file=sys.stderr)
    finish_check_in(database, check_in_id, "done", now())
    print(f"{label}: done")
