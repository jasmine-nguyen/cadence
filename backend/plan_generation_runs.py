"""Plan builds started from the app: one `plan_generation_runs` row each, recording the step it's on and how it ended.

Steps: analysing (checks) → paces (Claude) → scheduling (save) → syncing (COROS). One build runs at a time per
user (a unique index). A build still running after `STALE_AFTER` is marked failed: the worker Lambda stops at 15
minutes, so it can't still be going.

The goal holds age and injuries: it's read by the background build only, never returned or logged.
"""

import json
import uuid
from datetime import datetime, timedelta, timezone

from backend.db import Database

STALE_AFTER = timedelta(minutes=16)  # the worker Lambda's 15-minute limit, plus a minute


def utc_stamp(now: datetime) -> str:
    return now.astimezone(timezone.utc).isoformat(timespec="seconds")


_STALE_TABLES = ("plan_generation_runs", "check_ins")  # tables of jobs the worker Lambda runs


def fail_stale_runs(database: Database, table: str, user_id: str, now: datetime) -> None:
    """Mark the user's rows in `table` still running after `STALE_AFTER` failed: the worker Lambda has stopped."""
    if table not in _STALE_TABLES:  # the table name goes into the SQL: only fixed names
        raise ValueError("not a worker table")
    database.execute(
        f"UPDATE {table} SET status = 'failed', updated_at = ?"
        " WHERE user_id = ? AND status = 'running' AND created_at < ?",
        (utc_stamp(now), user_id, utc_stamp(now - STALE_AFTER)),
    )


def _fail_stale(database: Database, user_id: str, now: datetime) -> None:
    fail_stale_runs(database, "plan_generation_runs", user_id, now)


def start_run(database: Database, user_id: str, goal: dict, now: datetime) -> str | None:
    """Record a new running build and return its id, or None when one is already running."""
    _fail_stale(database, user_id, now)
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
    """End a build as 'done' or 'failed'."""
    database.execute(
        "UPDATE plan_generation_runs SET status = ?, plan_id = ?, watch_synced = ?, updated_at = ? WHERE id = ?",
        (status, plan_id, None if watch_synced is None else int(watch_synced), utc_stamp(now), run_id),
    )


def latest_run(database: Database, user_id: str, now: datetime) -> dict | None:
    """Her newest build as {id, status, step, watchSynced?} (never the goal), or None before any."""
    _fail_stale(database, user_id, now)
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


def run_goal(database: Database, run_id: str, now: datetime) -> tuple[str, dict] | None:
    """(user id, goal) for a build that's still running and not stale; None otherwise, so nothing is asked."""
    rows = database.execute(
        "SELECT user_id, goal_json FROM plan_generation_runs WHERE id = ? AND status = 'running' AND created_at >= ?",
        (run_id, utc_stamp(now - STALE_AFTER)),
    )
    return (rows[0]["user_id"], json.loads(rows[0]["goal_json"])) if rows else None
