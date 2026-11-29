"""Pause a plan (a holiday) and resume it later, with the remaining runs moved later by the days paused.

Pause sets the plan to 'paused' from today (Melbourne). Its runs stop being live, so the calendar
sync takes them off COROS from tomorrow and the nightly check never asks the planner. Resume moves
every planned run dated on or after the pause day by (resume day - pause day) days: the old rows
become 'replaced' and new rows carry a 'pause' adjustment (no AI). Weekdays shift with them. Then
the plan is active again and the sync puts the runs back on COROS. Both re-sync COROS straight away.

Pause can take a return date (`--back`, the first day back): it's stored as `paused_until` (the
last day off), and the nightly check resumes the plan from that day the same way (`resume_if_due`).

Run from the repo root:  python -m backend.plan_pause pause [--back YYYY-MM-DD] | resume [--from YYYY-MM-DD] [--user-id ID]
"""

import argparse
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from backend.calendar_sync import sync_calendar
from backend.cli_errors import cli_failures, resolve_user_id
from backend.coros_client import MELBOURNE
from backend.db import Database, backend_name, connect
from backend.secrets import get_secrets


class PlanPauseError(ValueError):
    """A pause or resume that can't happen. Messages hold only dates and counts."""


@dataclass
class PauseState:
    paused: bool
    paused_on: str | None  # None when not paused, or paused by hand without a date
    paused_until: str | None  # the last day off; None when paused until resumed by hand


@dataclass
class LeftOff:
    week: int  # counted from the plan's start date, so earlier pauses count too
    weeks_total: int
    done: int


@dataclass
class PauseSummary:
    paused_on: str
    left_off: LeftOff
    back_on: str | None  # first day back, when a return date was given


@dataclass
class ResumeSummary:
    first_day: str
    shift_days: int
    moved: int
    past_target: bool  # the last moved run is after the plan's target date
    left_off: LeftOff


def read_pause_state(database: Database, user_id: str) -> PauseState:
    """Whether the user's plan is paused. A paused plan stays paused until it's resumed, whatever `paused_until` says."""
    rows = database.execute(
        "SELECT paused_on, paused_until FROM plans WHERE user_id = ? AND status = 'paused'", (user_id,)
    )
    return PauseState(True, rows[0]["paused_on"], rows[0]["paused_until"]) if rows else PauseState(False, None, None)


def _plan(database: Database, user_id: str, status: str) -> dict:
    rows = database.execute(
        "SELECT id, start_date, weeks_total, target_date, paused_on FROM plans WHERE user_id = ? AND status = ?",
        (user_id, status),
    )
    if not rows:  # at most one: the one_active_plan index
        raise PlanPauseError(f"no {status} plan")
    return rows[0]


def _left_off(database: Database, plan: dict, day: date) -> LeftOff:
    elapsed = (day - date.fromisoformat(plan["start_date"])).days
    week = min(max(elapsed // 7 + 1, 1), plan["weeks_total"])
    [row] = database.execute("SELECT COUNT(*) AS done FROM workouts WHERE plan_id = ? AND status = 'done'", (plan["id"],))
    return LeftOff(week, plan["weeks_total"], row["done"])


def pause_plan(database: Database, user_id: str, today: date, back_on: date | None = None) -> PauseSummary:
    """Pause the active plan from today, until `back_on` (first day back) or until resumed by hand.

    Today's planned run (done or not) moves with the rest on resume.
    """
    if back_on is not None and back_on <= today:
        raise PlanPauseError("come back from tomorrow or later")
    plan = _plan(database, user_id, "active")
    paused_until = (back_on - timedelta(days=1)).isoformat() if back_on else None
    database.execute(
        "UPDATE plans SET status = 'paused', paused_on = ?, paused_until = ? WHERE id = ? AND status = 'active'",
        (today.isoformat(), paused_until, plan["id"]),
    )
    return PauseSummary(today.isoformat(), _left_off(database, plan, today), back_on.isoformat() if back_on else None)


def resume_plan(database: Database, user_id: str, today: date, first_day: date) -> ResumeSummary:
    """Resume the paused plan from `first_day` (after today), moving its remaining planned runs later."""
    plan = _plan(database, user_id, "paused")
    if plan["paused_on"] is None:
        raise PlanPauseError("paused without a pause date: set status by hand")
    if first_day <= today:
        raise PlanPauseError("resume from tomorrow or later")
    paused_on = date.fromisoformat(plan["paused_on"])
    shift = (first_day - paused_on).days  # at least 1: paused_on <= today < first_day
    rows = database.execute(
        "SELECT id, type, title, steps_json, planned_duration_s, planned_distance_km, session_type, why_today,"
        " scheduled_date FROM workouts"
        " WHERE plan_id = ? AND status = 'planned' AND scheduled_date >= ? ORDER BY scheduled_date",
        (plan["id"], plan["paused_on"]),
    )
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    adjustment_id = str(uuid.uuid4())
    moved = [(row, (date.fromisoformat(row["scheduled_date"]) + timedelta(days=shift)).isoformat()) for row in rows]

    statements = [(
        "INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
        " VALUES (?, ?, ?, 'app_edit', 'pause', ?, 0, ?)",  # app_edit: this command stands in for the app's button
        (adjustment_id, user_id, plan["id"], f"Back after {shift} days off: the rest of the plan moved {shift} days later.", now),
    )]
    # Old rows first: the one-live-workout-per-day index would refuse a new row on a still-planned day.
    statements += [("UPDATE workouts SET status = 'replaced' WHERE id = ? AND status = 'planned'", (row["id"],)) for row, _ in moved]
    statements += [(
        "INSERT INTO workouts (id, user_id, plan_id, adjustment_id, scheduled_date, type, title, steps_json,"
        " planned_duration_s, planned_distance_km, session_type, why_today, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?)",
        (str(uuid.uuid4()), user_id, plan["id"], adjustment_id, day, row["type"], row["title"], row["steps_json"],
         row["planned_duration_s"], row["planned_distance_km"], row["session_type"], row["why_today"], now),
    ) for row, day in moved]
    statements.append(("UPDATE plans SET status = 'active', paused_on = NULL, paused_until = NULL WHERE id = ?", (plan["id"],)))
    database.batch(statements)  # one transaction on both back ends

    last_day = moved[-1][1] if moved else None
    past_target = bool(plan["target_date"] and last_day and last_day > plan["target_date"])
    return ResumeSummary(first_day.isoformat(), shift, len(moved), past_target, _left_off(database, plan, paused_on))


def resume_if_due(database: Database, user_id: str, today: date, state: PauseState) -> ResumeSummary | None:
    """Resume from tomorrow when today is the pause's last day off (or later: a missed night), else None.

    An overdue resume still starts tomorrow, so the runs move further: the conservative choice.
    """
    if not (state.paused and state.paused_on and state.paused_until and today.isoformat() >= state.paused_until):
        return None
    return resume_plan(database, user_id, today, today + timedelta(days=1))


def main() -> None:
    parser = argparse.ArgumentParser(description="Pause the plan, or resume it with the remaining runs moved later.")
    parser.add_argument("--user-id", help="whose plan (default: the only user)")
    commands = parser.add_subparsers(dest="command", required=True)
    pause = commands.add_parser("pause", help="pause from today: no runs on COROS from tomorrow")
    pause.add_argument(
        "--back", dest="back_on", type=date.fromisoformat,
        help="first day back: the nightly check resumes the plan the night before (pausing after 22:00"
        " with tomorrow as the return date resumes a day later)",
    )
    resume = commands.add_parser("resume", help="resume: the remaining runs move later by the days paused")
    resume.add_argument("--from", dest="first_day", type=date.fromisoformat, help="first day back (default: tomorrow)")
    args = parser.parse_args()

    today = datetime.now(MELBOURNE).date()
    with cli_failures((PlanPauseError,)) as stage:
        secrets = get_secrets()
        database = connect(secrets)
        print(f"database: {backend_name(database)}")
        user_id = resolve_user_id(database, args.user_id)
        if args.command == "pause":
            paused = pause_plan(database, user_id, today, args.back_on)
            left = paused.left_off
            back = f", back on {paused.back_on}" if paused.back_on else ""
            print(f"paused from {paused.paused_on}: week {left.week} of {left.weeks_total}, {left.done} runs done{back}")
        else:
            resumed = resume_plan(database, user_id, today, args.first_day or today + timedelta(days=1))
            print(f"resumed from {resumed.first_day}: {resumed.moved} runs moved {resumed.shift_days} days later")
            if resumed.past_target:
                print("warning: the plan now ends after its target date")
        stage.name = "COROS sync"
        sync_calendar(database, secrets, user_id, today)


if __name__ == "__main__":
    main()
