"""Plan builds started from the app: one `plan_generation_runs` row each, recording the step it's on and how it ended.

Steps: analysing (until the worker claims it) → paces (checks, Claude) → scheduling (save), then done: the COROS
sync runs after done, and `watch_synced` records how it ended (NULL while still to come, 1 synced, 0 failed).
One build runs at a time per user (a unique index). A build still running after `STALE_AFTER`
has stopped (the worker Lambda stops at 15 minutes): it's marked failed, or done when an older build (from before
builds ended done first) stopped while `syncing` (its plan is saved; the nightly check adds the week).

The goal holds age and injuries: it's read by the background build only, never returned or logged.
"""

import json
import sqlite3
import sys
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable

from backend import coach_limits
from backend.db import Database, TursoSqlError
from backend.strength_days import needs_workout_where
from backend.user_time_zone import utc_stamp

STALE_AFTER = timedelta(minutes=16)  # the worker Lambda's 15-minute limit, plus a minute


# Tables of jobs the worker Lambda runs, and how a stopped one ends: a build stopped while syncing saved its plan
# (older builds only: a new one ends done before it syncs).
_STALE_ENDINGS = {
    "plan_generation_runs": "status = CASE WHEN step = 'syncing' THEN 'done' ELSE 'failed' END",
    "check_ins": "status = 'failed'",
    "pace_changes": "status = 'failed'",
}

# The coach jobs, by the refusal code an app change gets while one runs: `plan_overview.read_coach_state`'s flags.
COACH_JOBS = {"plan_building": "plan_generation_runs", "check_in_running": "check_ins",
              "pace_change_running": "pace_changes"}
# What each table's jobs count as under the usage limits (`coach_limits`).
_USAGE_KINDS = {"plan_generation_runs": "plan_build", "check_ins": "check_in", "pace_changes": "pace_change"}


def _worker_table(table: str) -> str:
    if table not in _STALE_ENDINGS:  # the table name goes into the SQL: only fixed names
        raise ValueError("not a worker table")
    return table


def fail_stale_runs(database: Database, table: str, user_id: str, now: datetime) -> None:
    """End the user's rows in `table` still running after `STALE_AFTER`: the worker Lambda has stopped."""
    database.execute(
        f"UPDATE {_worker_table(table)} SET {_STALE_ENDINGS[table]}, updated_at = ?"
        " WHERE user_id = ? AND status = 'running' AND created_at < ?",
        (utc_stamp(now), user_id, utc_stamp(now - STALE_AFTER)),
    )


def save_job_start(database: Database, insert: tuple[str, tuple], table: str, job_id: str, user_id: str,
                   now: datetime, *, limits_exempt: bool) -> bool:
    """Save a coach job's running row (`insert`, ON CONFLICT DO NOTHING on its one-running index) in one batch with
    her place under the usage limits (`coach_limits`) unless she's exempt. True when the row was saved, False when a
    running one held the index (no place taken). Raises `coach_limits.LimitReached`, nothing saved, when a limit stops
    it."""
    job_row = f"SELECT id FROM {_worker_table(table)} WHERE id = ?"
    return bool(coach_limits.save_with_claim(
        database, [insert], job_id, user_id, _USAGE_KINDS[table], now, limits_exempt=limits_exempt,
        read=(job_row, (job_id,)), when_sql=f"EXISTS ({job_row})", when_args=(job_id,)))


def start_run(database: Database, user_id: str, goal: dict, now: datetime, *, limits_exempt: bool) -> str | None:
    """Record a new running build and return its id, or None when one is already running. Unless she's exempt, the
    build claims its place in the same batch (`coach_limits`); raises `coach_limits.LimitReached`, nothing saved,
    when a limit stops it."""
    fail_stale_runs(database, "plan_generation_runs", user_id, now)
    run_id, stamp = str(uuid.uuid4()), utc_stamp(now)
    insert = ("INSERT INTO plan_generation_runs (id, user_id, status, step, goal_json, created_at, updated_at)"
              " VALUES (?, ?, 'running', 'analysing', ?, ?, ?) ON CONFLICT DO NOTHING",
              (run_id, user_id, json.dumps(goal), stamp, stamp))
    saved = save_job_start(database, insert, "plan_generation_runs", run_id, user_id, now, limits_exempt=limits_exempt)
    return run_id if saved else None  # not saved: another build won the one-running index


def set_step(database: Database, run_id: str, step: str, now: datetime) -> None:
    database.execute(
        "UPDATE plan_generation_runs SET step = ?, updated_at = ? WHERE id = ?", (step, utc_stamp(now), run_id))


def finish_run(database: Database, run_id: str, status: str, now: datetime, plan_id: str | None = None) -> None:
    """End a build as 'done' or 'failed'; one already ended (e.g. marked stale) is left as it is."""
    database.execute(
        "UPDATE plan_generation_runs SET status = ?, plan_id = ?, updated_at = ?"
        " WHERE id = ? AND status = 'running'",
        (status, plan_id, utc_stamp(now), run_id),
    )


def mark_watch_sync(database: Database, run_id: str, synced: bool, now: datetime) -> None:
    """Record a done build's COROS sync result, which ends `watchSyncPending`; `updated_at` is then the mark's time,
    no longer the done time."""
    database.execute(
        "UPDATE plan_generation_runs SET watch_synced = ?, updated_at = ? WHERE id = ? AND status = 'done'",
        (1 if synced else 0, utc_stamp(now), run_id),
    )


def watch_sync_pending_sql(user_id: str, now: datetime) -> tuple[str, tuple]:
    """An EXISTS expression (with its args): a build of hers ended done with its plan saved and its COROS sync still
    to come, started within `STALE_AFTER` (past that the worker Lambda can't still be syncing)."""
    return _recent_row_sql("plan_generation_runs", "status = 'done' AND plan_id IS NOT NULL AND watch_synced IS NULL",
                           user_id, now)


def _recent_row_sql(table: str, where: str, user_id: str, now: datetime) -> tuple[str, tuple]:
    """An EXISTS expression (with its args): a row of hers in `table` matching `where` (fixed SQL), started within
    `STALE_AFTER`."""
    return (f"EXISTS (SELECT 1 FROM {table} WHERE user_id = ? AND {where} AND created_at >= ?)",
            (user_id, utc_stamp(now - STALE_AFTER)))


def latest_run(database: Database, user_id: str, now: datetime) -> dict | None:
    """Her newest build as {id, status, step} (never the goal), or None before any."""
    fail_stale_runs(database, "plan_generation_runs", user_id, now)
    rows = database.execute(
        "SELECT id, status, step FROM plan_generation_runs WHERE user_id = ?"
        " ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (user_id,),
    )
    if not rows:
        return None
    return {"id": rows[0]["id"], "status": rows[0]["status"], "step": rows[0]["step"]}


def running_job_sql(table: str, user_id: str, now: datetime) -> tuple[str, tuple]:
    """An EXISTS expression (with its args): a job of hers in `table` (`_STALE_ENDINGS`'s) is running and not past
    `STALE_AFTER`, so the worker hasn't stopped."""
    return _recent_row_sql(_worker_table(table), "status = 'running'", user_id, now)


def finish_job(database: Database, table: str, job_id: str, status: str, now: datetime) -> None:
    """End a running coach job (a row in `table`); one already ended (e.g. marked stale) is left as it is."""
    database.execute(
        f"UPDATE {_worker_table(table)} SET status = ?, updated_at = ? WHERE id = ? AND status = 'running'",
        (status, utc_stamp(now), job_id))


def claim_job(database: Database, table: str, job_id: str, columns: str, now: datetime) -> dict | None:
    """Claim a running check-in or pace change (`table`) for the worker, returning its `columns` (fixed names). None
    when it's no longer running or already claimed (AWS may deliver the worker's event twice), so nothing is asked."""
    rows = database.execute(
        f"UPDATE {_worker_table(table)} SET claimed_at = ?, updated_at = ? WHERE id = ? AND status = 'running'"
        f" AND claimed_at IS NULL RETURNING {columns}",
        (utc_stamp(now), utc_stamp(now), job_id))
    return rows[0] if rows else None


def job_running(database: Database, table: str, user_id: str, now: datetime) -> bool:
    """`running_job_sql` on its own. Read-only: a stale job is left for `fail_stale_runs`."""
    sql, args = running_job_sql(table, user_id, now)
    return bool(database.execute(f"SELECT {sql} AS running", args)[0]["running"])


def build_running(database: Database, user_id: str, now: datetime) -> bool:
    """Whether a build of hers is running; one past `STALE_AFTER` has stopped (`latest_run` and `start_run` mark it
    failed). Read-only."""
    return job_running(database, "plan_generation_runs", user_id, now)


def claim_run(database: Database, run_id: str, now: datetime) -> tuple[str, dict] | None:
    """Claim a running, not stale build for the worker, moving it from analysing to paces: (user id, goal). None when
    it's no longer running, stale or already claimed (AWS may deliver the worker's event twice), so nothing is asked."""
    rows = database.execute(
        "UPDATE plan_generation_runs SET step = 'paces', updated_at = ?"
        " WHERE id = ? AND status = 'running' AND step = 'analysing' AND created_at >= ? RETURNING user_id, goal_json",
        (utc_stamp(now), run_id, utc_stamp(now - STALE_AFTER)),
    )
    return (rows[0]["user_id"], json.loads(rows[0]["goal_json"])) if rows else None


@dataclass
class CoachJobSteps:
    """What a coach job (a check-in, a pace change) does itself inside `run_coach_job`'s shared steps.

    `prepare(row, plan, logins)` → (situation, COROS session or None, reused by the watch sync); `ask(planner,
    situation)` → the planner's reply under `reply_key`; `statements(row, plan, situation, reply)` → the save batch
    (empty: nothing to save, still done), sent after a "not already changed today" guard; `is_conflict(row, plan,
    situation, reply)` → whether a rolled-back save was her edit (None: always), else the error is raised;
    `after_save(row, plan, situation, reply)`, run even with nothing saved, e.g. a summary."""

    prepare: Callable
    ask: Callable
    reply_key: str
    statements: Callable
    is_conflict: Callable | None = None
    after_save: Callable | None = None


def _start_fill_if_needed(database: Database, plan_id: str, today: date, label: str,
                          start_strength_fill: Callable[[str], None] | None) -> None:
    """Start the exercise-writing job for `plan_id` when a planned strength day still needs a workout; a failed or
    missing start leaves them for `--strength-only` (one fixed line)."""
    needs_sql, needs_args = needs_workout_where(plan_id, today.isoformat())
    [row] = database.execute(f"SELECT EXISTS (SELECT 1 FROM workouts WHERE {needs_sql}) AS needed", needs_args)
    if not row["needed"]:
        return
    try:
        if start_strength_fill is None:
            raise RuntimeError("no starter")
        start_strength_fill(plan_id)
    except Exception as error:  # the type only
        print(f"{label}: strength exercises not started ({type(error).__name__}); --strength-only fills them",
              file=sys.stderr)


def run_coach_job(database: Database, secrets: dict, table: str, job_id: str, columns: str, label: str, today: date,
                  client, steps: CoachJobSteps, start_strength_fill: Callable[[str], None] | None = None) -> None:
    """The worker steps a check-in and a pace change share: claim the job (`columns` of its row), re-check the plan,
    ask the coach, re-check, save all or nothing, update the watch and finish.

    Asks nothing when it's no longer running or already claimed (AWS may deliver the event twice), and fails the job
    when the plan already changed today or the active plan isn't the one it started on. A planner failure, another
    coach change today, a pause or her edit while the coach answered saves nothing. A COROS failure still ends done:
    the change is saved and the nightly check updates the watch. After a saved goal-date move, when a strength day in
    the added weeks still has no workout (no copy of its focus at the plan's length), `start_strength_fill(plan_id)`
    starts the exercise-writing job on its own run, with its own time; without a starter, or when it can't start,
    `--strength-only` fills them (still done). Output is fixed text plus `label`.
    """
    # Here: they load COROS and Claude, which the app server's cold start skips.
    from backend.account_logins import user_credentials
    from backend.calendar_sync import sync_calendar
    from backend.plan_adjustment import (
        PAUSED_MEANWHILE_REASON, SAVE_CONFLICT_REASON, adjusted_tonight, not_adjusted_tonight_guard,
    )
    from backend.planned_workouts import read_active_plan
    from backend.coach_calls import ask_coach, describe_call

    def now() -> datetime:
        return datetime.now(timezone.utc)

    def fail(why: str) -> None:
        finish_job(database, table, job_id, "failed", now())
        print(f"{label}: {why}", file=sys.stderr)

    row = claim_job(database, table, job_id, columns, now())
    if row is None:
        print(f"{label}: not running or already claimed; nothing was asked", file=sys.stderr)
        return
    user_id = row["user_id"]
    plan = read_active_plan(database, user_id)
    if adjusted_tonight(database, user_id, now()) or plan is None or plan["id"] != row["plan_id"]:
        return fail("the plan changed since it started; nothing was asked")
    saved = False
    try:
        secrets = user_credentials(database, secrets, user_id)  # her stored logins, never the secret's
        situation, coros = steps.prepare(row, plan, secrets)
        result = ask_coach(secrets, lambda planner: steps.ask(planner, situation), client)
        print(f"{label}: coach call {round(result['duration_ms'] / 1000)} s ({describe_call(result)})")
        if not result["ok"]:
            return fail(f"failed (planner {result['status']}); nothing was saved")
        reply = result[steps.reply_key]
        if adjusted_tonight(database, user_id, now()):  # the nightly check or another coach job saved meanwhile
            return fail(f"{SAVE_CONFLICT_REASON}; nothing was saved")
        if read_active_plan(database, user_id) is None:  # she paused while the coach answered
            return fail(f"{PAUSED_MEANWHILE_REASON}; nothing was saved")
        statements = steps.statements(row, plan, situation, reply)
        if statements:
            try:  # one transaction
                database.batch([not_adjusted_tonight_guard(user_id, now()), *statements])
            except (sqlite3.IntegrityError, TursoSqlError):  # another coach change today, or her edit meanwhile
                if steps.is_conflict is not None and not steps.is_conflict(row, plan, situation, reply):
                    raise
                return fail(f"{SAVE_CONFLICT_REASON}; nothing was saved")
            saved = True
        if steps.after_save is not None:
            steps.after_save(row, plan, situation, reply)
    except Exception as error:  # the type only: a message could hold account details
        if not saved:
            return fail(f"failed ({type(error).__name__}); nothing was saved")
        # The change is saved, so the job is done; only its summary is missing.
        print(f"{label}: the change is saved, but its summary wasn't ({type(error).__name__})", file=sys.stderr)
    try:
        sync_calendar(database, secrets, user_id, today, coros=coros)
    except Exception as error:
        print(f"{label}: COROS sync failed ({type(error).__name__}); the nightly check updates the watch",
              file=sys.stderr)
    if saved and reply["goal_shift_days"] and plan["strength_days_per_week"]:
        # The weeks the goal-date move added got strength days, copying the plan's workouts in the save; any still
        # without one (no workout of a focus at the plan's length) gets its exercises from the fill job's own run.
        _start_fill_if_needed(database, plan["id"], today, label, start_strength_fill)
    finish_job(database, table, job_id, "done", now())
    print(f"{label}: done")
