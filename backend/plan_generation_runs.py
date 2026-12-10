"""Plan builds started from the app: one `plan_generation_runs` row each, recording the step it's on and how it ended.

Steps: analysing (until the worker claims it) → paces (checks, Claude) → scheduling (save) → syncing (COROS). One
build runs at a time per user (a unique index). A build still running after `STALE_AFTER` has stopped (the worker
Lambda stops at 15 minutes): it's marked failed, or done with the watch not synced when it stopped while syncing (its
plan is saved; the nightly check adds the week).

The goal holds age and injuries: it's read by the background build only, never returned or logged.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone

from backend.db import Database

STALE_AFTER = timedelta(minutes=16)  # the worker Lambda's 15-minute limit, plus a minute


def utc_stamp(now: datetime) -> str:
    return now.astimezone(timezone.utc).isoformat(timespec="seconds")


# Tables of jobs the worker Lambda runs, and how a stopped one ends: a build stopped while syncing saved its plan.
_STALE_ENDINGS = {
    "plan_generation_runs": "status = CASE WHEN step = 'syncing' THEN 'done' ELSE 'failed' END,"
                            " watch_synced = CASE WHEN step = 'syncing' THEN 0 END",
    "check_ins": "status = 'failed'",
    "pace_changes": "status = 'failed'",
}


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


def start_run(database: Database, user_id: str, goal: dict, now: datetime) -> str | None:
    """Record a new running build and return its id, or None when one is already running."""
    fail_stale_runs(database, "plan_generation_runs", user_id, now)
    run_id, stamp = str(uuid.uuid4()), utc_stamp(now)
    database.execute(
        "INSERT INTO plan_generation_runs (id, user_id, status, step, goal_json, created_at, updated_at)"
        " VALUES (?, ?, 'running', 'analysing', ?, ?, ?) ON CONFLICT DO NOTHING",
        (run_id, user_id, json.dumps(goal), stamp, stamp),
    )
    return run_id if database.execute("SELECT id FROM plan_generation_runs WHERE id = ?", (run_id,)) else None


def set_step(database: Database, run_id: str, step: str, now: datetime) -> None:
    database.execute(
        "UPDATE plan_generation_runs SET step = ?, updated_at = ? WHERE id = ?", (step, utc_stamp(now), run_id))


def finish_run(database: Database, run_id: str, status: str, now: datetime, plan_id: str | None = None,
               watch_synced: bool | None = None) -> None:
    """End a build as 'done' or 'failed'; one already ended (e.g. marked stale) is left as it is."""
    database.execute(
        "UPDATE plan_generation_runs SET status = ?, plan_id = ?, watch_synced = ?, updated_at = ?"
        " WHERE id = ? AND status = 'running'",
        (status, plan_id, None if watch_synced is None else int(watch_synced), utc_stamp(now), run_id),
    )


def latest_run(database: Database, user_id: str, now: datetime) -> dict | None:
    """Her newest build as {id, status, step, watchSynced?} (never the goal), or None before any."""
    fail_stale_runs(database, "plan_generation_runs", user_id, now)
    rows = database.execute(
        "SELECT id, status, step, watch_synced FROM plan_generation_runs WHERE user_id = ?"
        " ORDER BY created_at DESC, rowid DESC LIMIT 1",
        (user_id,),
    )
    if not rows:
        return None
    row = rows[0]
    reply = {"id": row["id"], "status": row["status"], "step": row["step"]}
    if row["watch_synced"] is not None:
        reply["watchSynced"] = bool(row["watch_synced"])
    return reply


def running_job_sql(table: str, user_id: str, now: datetime) -> tuple[str, tuple]:
    """An EXISTS expression (with its args): a job of hers in `table` (`_STALE_ENDINGS`'s) is running and not past
    `STALE_AFTER`, so the worker hasn't stopped."""
    return (f"EXISTS (SELECT 1 FROM {_worker_table(table)} WHERE user_id = ? AND status = 'running'"
            " AND created_at >= ?)",
            (user_id, utc_stamp(now - STALE_AFTER)))


def finish_job(database: Database, table: str, job_id: str, status: str, now: datetime) -> None:
    """End a running check-in or pace change (`table`); one already ended (e.g. marked stale) is left as it is."""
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
