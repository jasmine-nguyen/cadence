"""What happens to today's missed or skipped plan run on a night the coach isn't asked: plain code, no Claude.

A miss, or a skip she marked too busy: an easy run is let go; a key run (any run that isn't easy, or the plan week's
longest, ties included) moves to the first later day of its plan week, from tomorrow, that's free and keeps the
week's rules (`week_rules.read_week_rules`, the app's move rules). Never into next week; with no such day it's let
go. Any other skip (not up to it, injury, no reason) is let go, whatever the run, and so is any run on a night that
eases or holds runs or while something hurts (`nightly_plan_changes`), or a day she ran outside the plan (she may have run it anyway). When unsure, hold back: no day inside poor recovery's or her cycle's easy days
is used, and a key run is let go after such a skip in the 6 days before today.

A move is saved like every plan change: today's row stays missed or skipped, and a planned copy on the new day
carries one 'nightly' adjustment with no AI (`used_ai` 0), all or nothing, before the COROS sync. The skip reason is
read only to choose the branch: never printed, logged or copied into the new rows. Added runs (`plan_id` NULL) never
count.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from backend.db import Database
from backend.plan_adjustment import nightly_adjusted_tonight, nightly_not_adjusted_guard
from backend.planned_workouts import (
    EASY_SESSION_TYPES,
    TOO_BUSY_SKIP_REASON,
    adjustment_insert,
    fail_batch_if_day_taken,
    fail_batch_if_exists,
    guarded_copy_insert,
    plan_week_start,
    read_active_plan,
    read_plan_workouts,
    read_skipped_workouts,
    read_taken_days,
    save_app_change,
    week_level,
    whole_minutes,
)
from backend.strength_days import strength_clash_guard
from backend.user_time_zone import utc_stamp
from backend.week_rules import read_week_rules
from backend.weekly_split import check_weekly_split
from backend.workout_comparison import DayComparison

HOLD_BACK_SKIP_DAYS = 6  # after a hold-back skip in these days before today, a key run is let go


# "none": nothing to handle; "already_adjusted": a rerun after tonight's change; "changed_meanwhile": another change
# saved first, nothing saved.
MissedRunAction = Literal["none", "already_adjusted", "let_go", "moved", "no_day", "changed_meanwhile"]


@dataclass
class MissedRunOutcome:
    action: MissedRunAction
    status: str | None = None  # "missed" or "skipped": today's run
    to_date: date | None = None  # "moved" only (with dry_run: where it would move)


def _skip_is_made_up(reason: str | None) -> bool:
    """Whether a skip is made up like a miss: only 'too busy'. Not up to it, injury or no reason mean let it go."""
    return reason == TOO_BUSY_SKIP_REASON


def _is_key_run(row: dict, week_rows: list[dict]) -> bool:
    """Whether `row` is worth moving: not an easy session, or at least as long as every run in `week_rows` (its plan
    week's runs), in whole minutes as the week's level counts them (`week_level`)."""
    if row.get("session_type") not in EASY_SESSION_TYPES:
        return True
    minutes = whole_minutes(row).total
    return minutes > 0 and minutes >= week_level(week_rows)["longest_run_min"]


def handle_missed_run(database: Database, user_id: str, today: date, comparison: DayComparison,
                      skipped: list[dict], recovery: dict | None, cycle: dict | None, now: datetime,
                      dry_run: bool = False, easing_tonight: bool = False,
                      plan: dict | None = None) -> MissedRunOutcome:
    """Let go or move today's missed or skipped plan run (module docstring). `skipped` is today's skipped rows with
    their `skip_reason` (only the active plan's carry a `plan_id`); `recovery` and `cycle` the coach's summaries.
    `easing_tonight`: the night eases runs in plain code (`nightly_plan_changes`) or something hurts, so any run is let go. `plan`: her
    active plan when the caller already read it. With `dry_run`, decides and saves nothing."""
    missed_ids = [o.workout_id for o in comparison.outcomes if o.status == "missed" and not o.ad_hoc]
    skip_reasons = {row["id"]: row["skip_reason"] for row in skipped if row["plan_id"] is not None}
    if not missed_ids and not skip_reasons:  # most nights: no read at all
        return MissedRunOutcome("none")
    plan = plan or read_active_plan(database, user_id)
    if plan is None:
        return MissedRunOutcome("none")
    # She ran outside the plan today (e.g. without starting the entry), or tonight eases runs: never move it to be
    # run again. Decided before reading the week (a rerun whose run is already done says "let go" too: nothing saved).
    if easing_tonight or comparison.unplanned_runs:
        return MissedRunOutcome("let_go", "missed" if missed_ids else "skipped")
    start = date.fromisoformat(plan["start_date"])
    week_start = plan_week_start(start, today)
    week_end = week_start + timedelta(days=6)
    week_rows = read_plan_workouts(database, user_id, plan["id"], week_start.isoformat(), week_end.isoformat(),
                                   with_moved_copy=True)
    # A run saved done stays done even when COROS returns nothing on a rerun; a practice night hasn't saved it missed.
    still_missed = ("missed", "planned") if dry_run else ("missed",)
    missed = [row for row in week_rows if row["id"] in missed_ids and row["status"] in still_missed]
    # A skip undone in the app since the nightly read is no longer skipped: nothing to handle.
    skips = [row for row in week_rows if row["id"] in skip_reasons and row["status"] == "skipped"]
    if missed:
        row, status, made_up = missed[0], "missed", True
    elif skips:
        row, status = skips[0], "skipped"
        made_up = _skip_is_made_up(skip_reasons[row["id"]])
    else:
        return MissedRunOutcome("none")
    let_go = MissedRunOutcome("let_go", status)
    if not made_up or not _is_key_run(row, week_rows):
        return let_go
    if nightly_adjusted_tonight(database, user_id, now):  # a rerun: tonight is already handled
        return MissedRunOutcome("already_adjusted", status)
    recent_skips = read_skipped_workouts(database, user_id, (today - timedelta(days=HOLD_BACK_SKIP_DAYS)).isoformat(),
                                         (today - timedelta(days=1)).isoformat())
    if any(skip["plan_id"] is not None and not _skip_is_made_up(skip["skip_reason"]) for skip in recent_skips):
        return let_go

    # When unsure, hold back: no hard session inside an easy window.
    avoid_days = max(recovery["easy_days"] if recovery and recovery["poor"] else 0, (cycle or {}).get("easy_days", 0))
    taken = {date.fromisoformat(day) for day in read_taken_days(
        database, user_id, (today + timedelta(days=1)).isoformat(), week_end.isoformat())}
    # A practice night's run is still planned: leave it out of the held runs, the check adds it back as moved.
    # A short week 1 holds its own share. The move only lands after today, and a missed plan run means today is
    # on or after the first day, so it never lands before the plan's first day.
    rules = read_week_rules(database, user_id, plan["id"], start, today,
                            check_weekly_split(plan["days_per_week"], plan["strength_days_per_week"]),
                            date.fromisoformat(plan["first_day"]), exclude_ids={row["id"]})
    first_day = today + timedelta(days=avoid_days + 1)
    days = (first_day + timedelta(days=offset) for offset in range((week_end - first_day).days + 1))
    to_date = next((day for day in days if day not in taken and rules.broken_by_added_run(row, day) is None), None)
    if to_date is None:
        return MissedRunOutcome("no_day", status)
    moved = MissedRunOutcome("moved", status, to_date)
    if dry_run:
        return moved

    adjustment_id, created_at = str(uuid.uuid4()), utc_stamp(now)
    reason = (f"Moved from {today:%a}, when it was missed." if status == "missed"
              else f"Moved from {today:%a}, after you skipped it.")
    statements = [
        nightly_not_adjusted_guard(user_id, now),
        fail_batch_if_day_taken(user_id, plan["id"], to_date.isoformat()),
        fail_batch_if_exists(user_id, plan["id"], "SELECT 1 FROM workouts WHERE id = ? AND status != ?",
                             (row["id"], status)),  # still missed or skipped
        adjustment_insert(adjustment_id, user_id, plan["id"], "nightly", "missed" if status == "missed" else "skip",
                          reason, False, created_at),
        guarded_copy_insert(row, user_id, plan["id"], adjustment_id, to_date.isoformat(), reason, created_at),
        strength_clash_guard(user_id, plan["id"], [to_date.isoformat()], rules.strength),
    ]
    if not save_app_change(database, statements, adjustment_id, {row["id"]: to_date.isoformat()},
                           old_statuses=("missed", "skipped")):
        return MissedRunOutcome("changed_meanwhile", status)
    return moved
