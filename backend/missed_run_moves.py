"""What happens to today's missed or skipped plan session on a night the coach isn't asked: plain code, no Claude.

A missed plan run, or a plan run or strength day she skipped as too busy, shifts the week back a day: it moves to
tomorrow, and every plan session (runs and strength days alike) from tomorrow up to the first rest day of its plan
week moves one day later. That rest day is used up; everything after it, next week and the goal date stay as they
were (tomorrow a rest day: only today's session moves). A strength day that just passes without Mark done never
starts one (it may have been done).

Nothing shifts and today's session is let go when: no rest day is left this plan week; a day on the way holds a done,
missed or skipped session or a run or walk she added (her own entries never move); the shifted week breaks a week
rule (`week_rules.read_week_rules`, the app's move rules, strength days included); a hard session would land inside
poor recovery's or her cycle's easy days (`plan_easing.ease_rule`, so the shift and tonight's ease agree on what's
hard); after a hold-back skip (not up to it, injury, no reason) in the 6 days before today; on a night that eases or
holds runs or while something hurts (`nightly_plan_changes`); or on a day she ran outside the plan (she may have run
it anyway). Any other skip of today's session (not up to it, injury, no reason) is let go too.

A shift is saved like every plan change, all or nothing, before the COROS sync: today's row stays missed or skipped
and its planned copy on tomorrow carries a 'nightly' no-AI adjustment of kind 'missed' or 'skip' (a week's level
spots it as a moved copy: `level_rows`); the sessions sliding a day later are replaced by copies under a second
'nightly' no-AI 'reschedule' adjustment, so they still count. A strength day's copy keeps its GM2 workout, so the
nightly push sends it on its new day. The skip reason is read only to choose the branch: never printed, logged or
copied into the new rows. Added runs (`plan_id` NULL) never count.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Literal

from backend.db import Database
from backend.plan_adjustment import nightly_adjusted_tonight, nightly_not_adjusted_guard
from backend.plan_easing import ease_rule, ease_windows
from backend.planned_workouts import (
    PLANNED_STATUS,
    SKIPPED_STATUS,
    TOO_BUSY_SKIP_REASON,
    adjustment_insert,
    fail_batch_if_exists,
    guarded_copy_insert,
    plan_week_start,
    read_active_plan,
    read_outside_plan,
    read_plan_workouts,
    read_skipped_workouts,
    replace_all_or_fail,
    save_app_change,
)
from backend.strength_days import read_skipped_strength_day, read_strength_days, strength_clash_guard
from backend.user_time_zone import utc_stamp
from backend.week_rules import read_week_rules
from backend.weekly_split import check_weekly_split
from backend.workout_comparison import DayComparison

HOLD_BACK_SKIP_DAYS = 6  # after a hold-back skip in these days before today, today's session is let go


# "none": nothing to handle; "already_adjusted": a rerun after tonight's change; "changed_meanwhile": another change
# saved first, nothing saved.
MissedRunAction = Literal["none", "already_adjusted", "let_go", "moved", "no_day", "changed_meanwhile"]


@dataclass
class MissedRunOutcome:
    action: MissedRunAction
    status: str | None = None  # "missed" or "skipped": today's session
    to_date: date | None = None  # "moved" only (with dry_run: where it would move): tomorrow
    shifted: int = 0  # "moved" only: the sessions after it moved a day later
    sent_strength: str | None = None  # "moved" only: today's skipped strength day's GM2 name, already sent


def _skip_is_made_up(reason: str | None) -> bool:
    """Whether a skip is made up like a miss: only 'too busy'. Not up to it, injury or no reason mean let it go."""
    return reason == TOO_BUSY_SKIP_REASON


def _shift_chain(sessions: list[dict], added: list[dict], tomorrow: date,
                 week_end: date) -> tuple[list[dict], date] | None:
    """The plan sessions that slide a day later, from `tomorrow` up to the first rest day, and that rest day; None
    when a day on the way holds a done, missed or skipped session or one she added (`added`), or no rest day is left
    by `week_end`. `sessions`: the plan's runs and strength days over those days, any status but replaced."""
    by_day: dict[str, list[dict]] = {}
    for row in sessions:
        by_day.setdefault(row["scheduled_date"], []).append(row)
    added_days = {row["scheduled_date"] for row in added}
    chain = []
    day = tomorrow
    while day <= week_end:
        iso = day.isoformat()
        if iso in added_days:
            return None
        rows = by_day.get(iso, [])
        if not rows:
            return chain, day
        if any(row["status"] != PLANNED_STATUS for row in rows):
            return None
        chain += rows
        day += timedelta(days=1)
    return None


def handle_missed_run(database: Database, user_id: str, today: date, comparison: DayComparison,
                      skipped: list[dict], recovery: dict | None, cycle: dict | None, now: datetime,
                      dry_run: bool = False, easing_tonight: bool = False,
                      plan: dict | None = None) -> MissedRunOutcome:
    """Let go of today's missed or skipped plan session, or shift the week back a day (module docstring). `skipped`
    is today's skipped runs with their `skip_reason` (only the active plan's carry a `plan_id`; today's skipped
    strength day is read here); `recovery` and `cycle` the coach's summaries. `easing_tonight`: the night eases runs
    in plain code (`nightly_plan_changes`) or something hurts, so it's let go. `plan`: her active plan when the caller
    already read it. With `dry_run`, decides and saves nothing."""
    missed_ids = [o.workout_id for o in comparison.outcomes if o.status == "missed" and not o.ad_hoc]
    skip_reasons = {row["id"]: row["skip_reason"] for row in skipped if row["plan_id"] is not None}
    plan = plan or read_active_plan(database, user_id)
    if plan is None:
        return MissedRunOutcome("none")
    strength_skip = None if missed_ids or skip_reasons else read_skipped_strength_day(
        database, user_id, plan["id"], today.isoformat())
    if not missed_ids and not skip_reasons and strength_skip is None:
        return MissedRunOutcome("none")
    # She ran outside the plan today (e.g. without starting the entry), or tonight eases runs: never move it to be
    # run again. Decided before reading the week (a rerun whose run is already done says "let go" too: nothing saved).
    if easing_tonight or comparison.unplanned_runs:
        return MissedRunOutcome("let_go", "missed" if missed_ids else "skipped")
    start = date.fromisoformat(plan["start_date"])
    week_end = plan_week_start(start, today) + timedelta(days=6)
    tomorrow = today + timedelta(days=1)
    # A run saved done stays done even when COROS returns nothing on a rerun; a practice night hasn't saved it missed.
    still_missed = ("missed", "planned") if dry_run else ("missed",)
    today_rows = read_plan_workouts(database, user_id, plan["id"], today.isoformat(), today.isoformat())
    missed = [row for row in today_rows if row["id"] in missed_ids and row["status"] in still_missed]
    # A skip undone in the app since the nightly read is no longer skipped: nothing to handle.
    skips = [row for row in today_rows if row["id"] in skip_reasons and row["status"] == SKIPPED_STATUS]
    if missed:
        row, status, made_up = missed[0], "missed", True
    elif skips:
        row, status = skips[0], "skipped"
        made_up = _skip_is_made_up(skip_reasons[row["id"]])
    elif strength_skip is not None:
        row, status, made_up = strength_skip, "skipped", _skip_is_made_up(strength_skip["skip_reason"])
    else:
        return MissedRunOutcome("none")
    let_go = MissedRunOutcome("let_go", status)
    if not made_up:
        return let_go
    if nightly_adjusted_tonight(database, user_id, now):  # a rerun: tonight is already handled
        return MissedRunOutcome("already_adjusted", status)
    recent_skips = read_skipped_workouts(database, user_id, (today - timedelta(days=HOLD_BACK_SKIP_DAYS)).isoformat(),
                                         (today - timedelta(days=1)).isoformat())
    if any(skip["plan_id"] is not None and not _skip_is_made_up(skip["skip_reason"]) for skip in recent_skips):
        return let_go

    no_day = MissedRunOutcome("no_day", status)
    if today >= week_end:
        return no_day
    first, last = tomorrow.isoformat(), week_end.isoformat()
    runs = read_plan_workouts(database, user_id, plan["id"], first, last)
    strength = read_strength_days(database, user_id, plan["id"], first, last,
                                  statuses=(PLANNED_STATUS, "completed", SKIPPED_STATUS))
    added_runs, added_walks = read_outside_plan(database, user_id, first, last)  # planned or done: a skip frees it
    found = _shift_chain(runs + strength, added_runs + added_walks, tomorrow, week_end)
    if found is None:
        return no_day
    chain, rest_day = found
    new_days = {item["id"]: date.fromisoformat(item["scheduled_date"]) + timedelta(days=1) for item in chain}

    # When unsure, hold back: no hard session lands inside poor recovery's or her cycle's easy days.
    windows = ease_windows(today, recovery, cycle, [])
    landings = [(row, tomorrow), *[(item, new_days[item["id"]]) for item in chain]]
    if any((eased := ease_rule({**item, "status": PLANNED_STATUS, "scheduled_date": day.isoformat()}, today,
                               windows)) and eased[0]
           for item, day in landings if item["type"] != "strength"):
        return no_day
    # A practice night's run is still planned: leave it out of the held runs, the check adds it back as moved.
    # A short week 1 holds its own share. The shift only lands after today, and a missed plan session means today
    # is on or after the first day, so it never lands before the plan's first day.
    rules = read_week_rules(database, user_id, plan["id"], start, today,
                            check_weekly_split(plan["days_per_week"], plan["strength_days_per_week"]),
                            date.fromisoformat(plan["first_day"]), exclude_ids={row["id"]})
    if rules.broken_by_moves(new_days, [(row, tomorrow)]) is not None:
        return no_day
    sent_strength = _sent_strength_name(database, user_id, today) if row["type"] == "strength" else None
    moved = MissedRunOutcome("moved", status, tomorrow, len(chain), sent_strength)
    if dry_run:
        return moved

    move_id, shift_id, created_at = str(uuid.uuid4()), str(uuid.uuid4()), utc_stamp(now)
    reason = (f"Moved from {today:%a}, when it was missed." if status == "missed"
              else f"Moved from {today:%a}, after you skipped it.")
    shift_reason = f"Moved a day later, after {today:%a}'s session."
    chain_ids = [item["id"] for item in chain]
    not_chain = f" AND id NOT IN ({', '.join('?' * len(chain_ids))})" if chain_ids else ""
    run_days = sorted({day.isoformat() for item, day in landings if item["type"] != "strength"})
    statements = [
        nightly_not_adjusted_guard(user_id, now),
        # Her edit meanwhile wins: any other session from tomorrow to the rest day (a skipped added run frees its day).
        fail_batch_if_exists(user_id, plan["id"],
                             "SELECT 1 FROM workouts WHERE user_id = ? AND scheduled_date BETWEEN ? AND ?"
                             " AND ((plan_id = ? AND status != 'replaced')"
                             f" OR (plan_id IS NULL AND status IN ('planned', 'completed'))){not_chain}",
                             (user_id, first, rest_day.isoformat(), plan["id"], *chain_ids)),
        fail_batch_if_exists(user_id, plan["id"], "SELECT 1 FROM workouts WHERE id = ? AND status != ?",
                             (row["id"], status)),  # still missed or skipped
        strength_clash_guard(user_id, plan["id"], run_days, rules.strength),  # sees the week as it was read
    ]
    if chain:
        statements += replace_all_or_fail(chain_ids, shift_id, user_id, plan["id"], "reschedule", shift_reason,
                                          created_at, source="nightly")
        statements += [guarded_copy_insert(item, user_id, plan["id"], shift_id, new_days[item["id"]].isoformat(),
                                           shift_reason, created_at) for item in chain]
    statements += [
        adjustment_insert(move_id, user_id, plan["id"], "nightly", "missed" if status == "missed" else "skip",
                          reason, False, created_at),
        guarded_copy_insert(row, user_id, plan["id"], move_id, tomorrow.isoformat(), reason, created_at),
    ]
    saved_days = {**{item_id: day.isoformat() for item_id, day in new_days.items()}, row["id"]: tomorrow.isoformat()}
    if not save_app_change(database, [s for s in statements if s is not None], move_id, saved_days,
                           old_statuses=("replaced", "missed", "skipped"),
                           more_adjustment_ids=(shift_id,) if chain else ()):
        return MissedRunOutcome("changed_meanwhile", status)
    return moved


def _sent_strength_name(database: Database, user_id: str, today: date) -> str | None:
    """The GM2 name of today's strength workout when it was sent (its latest send), else None."""
    rows = database.execute(
        "SELECT name, status FROM strength_push_history WHERE user_id = ? AND scheduled_date = ?"
        " ORDER BY version DESC LIMIT 1", (user_id, today.isoformat()))
    return rows[0]["name"] if rows and rows[0]["status"] == "sent" else None
