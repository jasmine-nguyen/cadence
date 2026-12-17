"""What happens to today's missed or skipped plan run on a night the coach isn't asked: plain code, no Claude.

A miss, or a skip she marked too busy: an easy run is let go; a key run (any run that isn't easy, or the plan week's
longest, ties included) moves to the first later day of its plan week, from tomorrow, that's free and keeps the week's
rules (`week_rule_broken`, the app's move rules). Never into next week; with no such day it's let go. Any other skip
(not up to it, injury, no reason) is let go, whatever the run. When unsure, hold back: no day inside poor recovery's or
her cycle's easy days is used, and a key run is let go after such a skip in the 6 days before today.

A move is saved like every plan change: today's row stays missed or skipped, and a planned copy on the new day carries
one 'nightly' adjustment with no AI (`used_ai` 0), all or nothing, before the COROS sync. The skip reason is read
only to choose the branch: never printed, logged or copied into the new rows. Added runs (`plan_id` NULL) never count.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable

from backend.db import Database
from backend.plan_generation_runs import utc_stamp
from backend.plan_adjustment import nightly_adjusted_tonight, nightly_not_adjusted_guard
from backend.planned_workouts import (
    EASY_SESSION_TYPES,
    adjustment_insert,
    fail_batch_if_day_taken,
    fail_batch_if_exists,
    guarded_copy_insert,
    plan_week_start,
    planned_minutes,
    read_active_plan,
    read_plan_workouts,
    read_skipped_workouts,
    read_taken_days,
    read_workout_for_copy,
    save_app_change,
)
from backend.strength_days import strength_clash_guard
from backend.workout_comparison import DayComparison
from backend.workout_reschedule import week_rule_broken

MOVED_SKIP_REASON = "too-busy"  # the one skip treated like a miss; the others mean "don't make it up"
HOLD_BACK_SKIP_DAYS = 6  # after a hold-back skip in these days before today, a key run is let go


@dataclass
class MissedRunOutcome:
    action: str  # "none" (nothing to handle), "let_go", "moved", "no_day" or "changed_meanwhile"
    status: str | None = None  # "missed" or "skipped": today's run
    from_date: date | None = None
    to_date: date | None = None  # "moved" only (with dry_run: where it would move)


def skip_action(reason: str | None) -> str:
    """"like_missed" for a too-busy skip, else "let_go" (not up to it, injury, no reason)."""
    return "like_missed" if reason == MOVED_SKIP_REASON else "let_go"


def is_key_run(row: dict, week_rows: list[dict]) -> bool:
    """Whether `row` is worth moving: not an easy session, or at least as long as every run in `week_rows` (its plan
    week's runs)."""
    if row.get("session_type") not in EASY_SESSION_TYPES:
        return True
    minutes = planned_minutes(row)
    longest = max((m for m in map(planned_minutes, week_rows) if m is not None), default=None)
    return minutes is not None and longest is not None and minutes >= longest


def pick_move_day(today: date, week_end: date, taken_days: set[date], avoid_until: date,
                  rule_ok: Callable[[date], bool]) -> date | None:
    """The first day from tomorrow (and after `avoid_until`) to `week_end` that isn't taken and passes `rule_ok`."""
    day = max(today, avoid_until) + timedelta(days=1)
    while day <= week_end:
        if day not in taken_days and rule_ok(day):
            return day
        day += timedelta(days=1)
    return None


def handle_missed_run(database: Database, user_id: str, today: date, comparison: DayComparison,
                      skipped: list[dict], recovery: dict | None, cycle: dict | None, now: datetime,
                      dry_run: bool = False) -> MissedRunOutcome:
    """Let go or move today's missed or skipped plan run (module docstring). `skipped` is today's skipped rows with
    their `skip_reason`; `recovery` and `cycle` the coach's summaries. With `dry_run`, decides and saves nothing."""
    plan = read_active_plan(database, user_id)
    if plan is None or nightly_adjusted_tonight(database, user_id, now):  # a rerun: tonight is already handled
        return MissedRunOutcome("none")
    # A run saved done stays done even when COROS returns nothing on a rerun; a practice night hasn't saved it missed.
    missed = [o.workout_id for o in comparison.outcomes if o.status == "missed" and not o.ad_hoc]
    still_missed = ("missed", "planned") if dry_run else ("missed",)
    missed = [row["id"] for row in database.execute(
        f"SELECT id FROM workouts WHERE user_id = ? AND id IN ({', '.join('?' * len(missed))})"
        f" AND status IN ({', '.join('?' * len(still_missed))}) ORDER BY created_at, id",
        (user_id, *missed, *still_missed))] if missed else []
    skips = [row for row in skipped if row["plan_id"] == plan["id"]]
    if missed:
        workout_id, status, like_missed = missed[0], "missed", True
    elif skips:
        workout_id, status = skips[0]["id"], "skipped"
        like_missed = skip_action(skips[0]["skip_reason"]) == "like_missed"
    else:
        return MissedRunOutcome("none")
    let_go = MissedRunOutcome("let_go", status, today)
    if not like_missed:
        return let_go

    start = date.fromisoformat(plan["start_date"])
    week_start = plan_week_start(start, today)
    week_end = week_start + timedelta(days=6)
    row = read_workout_for_copy(database, user_id, workout_id)
    week_rows = read_plan_workouts(database, user_id, plan["id"], week_start.isoformat(), week_end.isoformat())
    if row is None or not is_key_run(row, week_rows):
        return let_go
    recent_skips = read_skipped_workouts(database, user_id, (today - timedelta(days=HOLD_BACK_SKIP_DAYS)).isoformat(),
                                         (today - timedelta(days=1)).isoformat())
    if any(skip["plan_id"] is not None and skip_action(skip["skip_reason"]) == "let_go" for skip in recent_skips):
        return let_go

    avoid_days = 0  # when unsure, hold back: no hard session inside an easy window
    if recovery and recovery["poor"]:
        avoid_days = recovery["easy_days"]
    if cycle and "easy_days" in cycle:
        avoid_days = max(avoid_days, cycle["easy_days"])
    taken = {date.fromisoformat(day) for day in read_taken_days(
        database, user_id, (today + timedelta(days=1)).isoformat(), week_end.isoformat())}
    row = dict(row, id=workout_id)  # a practice night's run is still planned: the rule check swaps it for the copy
    strength_items: list[dict] = []

    def rule_ok(day: date) -> bool:
        rule, items = week_rule_broken(database, user_id, plan["id"], start, today, {}, added=[(row, day)])
        strength_items[:] = items
        return rule is None

    to_date = pick_move_day(today, week_end, taken, today + timedelta(days=avoid_days), rule_ok)
    if to_date is None:
        return MissedRunOutcome("no_day", status, today)
    moved = MissedRunOutcome("moved", status, today, to_date)
    if dry_run:
        return moved

    adjustment_id, created_at = str(uuid.uuid4()), utc_stamp(now)
    reason = (f"Moved from {today:%a}, when it was missed." if status == "missed"
              else f"Moved from {today:%a}, after you skipped it.")
    statements = [
        nightly_not_adjusted_guard(user_id, now),
        fail_batch_if_day_taken(user_id, plan["id"], to_date.isoformat()),
        fail_batch_if_exists(user_id, plan["id"], "SELECT 1 FROM workouts WHERE id = ? AND status != ?",
                             (workout_id, status)),  # still missed or skipped
        adjustment_insert(adjustment_id, user_id, plan["id"], "nightly", "missed" if status == "missed" else "skip",
                          reason, False, created_at),
        guarded_copy_insert(row, user_id, plan["id"], adjustment_id, to_date.isoformat(), reason, created_at),
    ]
    guard = strength_clash_guard(user_id, plan["id"], [to_date.isoformat()], strength_items)
    if guard:
        statements.append(guard)
    if not save_app_change(database, statements, adjustment_id, {workout_id: to_date.isoformat()},
                           old_statuses=("missed", "skipped")):
        return MissedRunOutcome("changed_meanwhile", status, today)
    return moved
