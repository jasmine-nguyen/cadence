"""Claude's nightly plan adjustment: ask whether tonight's plan needs changing, and save the checked changes.

`adjust_tonight` builds tonight's data from the database (`build_situation`), asks the planner, and
saves each change in one all-or-nothing transaction (`apply_adjustment`): old runs become 'replaced', new runs carry the
change's adjustment and its reason as WHY TODAY. The calendar sync then puts the changes on COROS.

`main` previews the decision for fixed example nights instead: no database, no COROS, nothing saved.
Run from the repo root with one example name, or `all`:
    PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_adjustment all

With no name it lists the examples and calls nothing. Cost: one paid Claude call (Opus) per example night,
two if the first reply fails the checks, so `all` is twelve to twenty-four calls. The prompts are
`backend/prompts/coaching_rules.md` + `backend/prompts/nightly_adjustment.md`.
"""

import sqlite3
import sys
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone

from backend.coros_client import MELBOURNE
from backend.db import Database, TursoSqlError
from backend.menstrual_cycle import read_period_starts, summarise_cycle
from backend.plan_generation import format_workout_lines
from backend.plan_generation_runs import utc_stamp
from backend.plan_pause import mark_break_coach_asked, read_return_from_break
from backend.planned_workouts import (
    adjustment_insert, copied_workout_insert, guarded_adjustment_insert, plan_week, plan_week_start, planned_minutes,
    planned_run_minutes, planner_workout_insert,
    read_active_plan, read_day_workouts, read_held_workouts, read_plan_workouts, read_planned_workouts,
    read_skipped_workouts, read_workout_for_copy, replace_workout_update,
)
from backend.plan_validation import NON_RUN_SESSION_TYPES, RULE_REACH_DAYS
from backend.recovery_signals import RECOVERY_WINDOW_DAYS, read_daily_signals, summarise_recovery
from backend.weekly_split import check_weekly_split
from backend.workout_comparison import DayComparison
from backend.workout_feedback import read_recent_feedback
from backend.workout_planner import GOAL_SHIFT_DAYS, format_failure
from backend.secrets import fill_from_env, get_secrets
from backend.strength_days import strength_clash_where, strength_rule_items
from backend.workout_planners.claude import ask_claude
from backend.workout_steps import heart_rate_bands, read_heart_rate

# Example nights' last 3 days (oldest first), summarised the same way as a real night's (`summarise_recovery`).
_NORMAL_DAILY = [{"sleep_hrv": 56, "hrv_baseline": 55, "rhr": 58, "training_load": 35, "load_ratio": 1.0}] * 3
_LOW_DAILY = [  # HRV low every night and a high load ratio
    {"sleep_hrv": 46, "hrv_baseline": 55, "rhr": 61, "training_load": 62, "load_ratio": 1.5},
    {"sleep_hrv": 44, "hrv_baseline": 55, "rhr": 62, "training_load": 65, "load_ratio": 1.55},
    {"sleep_hrv": 43, "hrv_baseline": 55, "rhr": 62, "training_load": 66, "load_ratio": 1.6},
]
_LOW_HRV_ONLY_DAILY = [  # HRV low every night, nothing else
    {"sleep_hrv": 46, "hrv_baseline": 55, "rhr": 58, "training_load": 35, "load_ratio": 1.0},
    {"sleep_hrv": 45, "hrv_baseline": 55, "rhr": 58, "training_load": 35, "load_ratio": 1.0},
    {"sleep_hrv": 44, "hrv_baseline": 55, "rhr": 58, "training_load": 35, "load_ratio": 1.0},
]
_LOW_TWO_NIGHTS = [_NORMAL_DAILY[0], _LOW_HRV_ONLY_DAILY[1], _LOW_HRV_ONLY_DAILY[2]]  # HRV low on the last 2 nights

# The coming week: (days after today, session type, title, minutes). Dates not listed are rest days.
_WEEK = [
    (1, "easy_run", "Easy run 30 min", 30),
    (2, "intervals", "Intervals 5 × 1 min", 35),
    (4, "easy_run", "Easy run 30 min", 30),
    (6, "long_easy_run", "Long easy run 45 min", 45),
]
# The week after a missed Friday hard session: long run on Sunday, Saturday free for a move.
_FRIDAY_WEEK = [
    (2, "long_easy_run", "Long easy run 45 min", 45),
    (4, "easy_run", "Easy run 30 min", 30),
    (5, "intervals", "Intervals 5 × 1 min", 35),
    (7, "easy_run", "Easy run 30 min", 30),
]
_EXAMPLE_WALK_MIN = 10  # an example run's warm-up and cool-down walks: its running minutes are the rest


def _night(today: date, outcome: str, daily: list[dict], cycle: dict | None = None,
           skip_reason: str | None = None, back_from_break: bool = False,
           today_session: tuple[str, str, int] = ("easy_run", "Easy run 30 min", 30),
           week: list[tuple] | None = None) -> dict:
    """One example night: today's `today_session` (session type, title, minutes; an easy run by default) with
    `outcome` (done/missed/skipped, with `skip_reason`), then the coming week: `_WEEK`, all plan week 3, or a given
    `week` split into Mon–Sun plan weeks from week 3. `back_from_break`: no run today, and tomorrow is her first
    run back after 20 days without one."""
    session_type, title, minutes = today_session
    today_outcome = {"workout_id": "w-today", "date": today.isoformat(), "title": title,
                     "status": outcome, "session_type": session_type, "duration_min": minutes,
                     "run_min": minutes - _EXAMPLE_WALK_MIN,
                     "actual_min": minutes if outcome == "done" else None}
    if skip_reason is not None:
        today_outcome["skip_reason"] = skip_reason
    night = {
        "today": today.isoformat(),
        "is_sunday": today.weekday() == 6,
        "today_outcomes": [today_outcome],
        "upcoming": [
            {"workout_id": f"w-{offset}", "date": (today + timedelta(days=offset)).isoformat(),
             "week": 3 if week is None else 3 + (today.weekday() + offset) // 7,
             "session_type": session_type, "title": title, "duration_min": minutes,
             "run_min": minutes - _EXAMPLE_WALK_MIN}
            for offset, session_type, title, minutes in (_WEEK if week is None else week)
        ],
        "recovery": summarise_recovery([dict(day, date=(today - timedelta(days=back)).isoformat())
                                        for back, day in zip((2, 1, 0), daily)], today),
        "life_events": [],
        "unplanned_runs": [],
        "weekly_split": {"run_days": 4, "strength_days": 0},  # Jas's split
        "heart_rate": None,  # no saved values: the coach writes effort targets
        "later_in_plan_week": [],
        "recent_feedback": [],
        "skipped_runs": [],
        "progression": {"name": "balanced", "max_run_min": None},
    }
    if cycle is not None:
        night["cycle"] = cycle
    if back_from_break:
        night["today_outcomes"] = []
        night["return_from_break"] = {"days_off": 20, "first_run_back": (today + timedelta(days=1)).isoformat()}
    return night


def example_situations(today: date) -> dict[str, dict]:
    """The example nights, one per rule. Each is a night the nightly check would send to the planner
    (a Sunday, a day that didn't go to plan, a skipped run, the night before her first run back after a long
    break, or poor recovery with a hard session or long run in the next 3 days), except `normal`, which checks
    the default. Cycle data here is made up: the real nightly check sends none yet.
    Add more nights as one entry each."""
    sunday = today + timedelta(days=(6 - today.weekday()) % 7)
    friday = today + timedelta(days=(4 - today.weekday()) % 7)
    wednesday = today + timedelta(days=(2 - today.weekday()) % 7)
    return {
        "normal": _night(today, "done", _NORMAL_DAILY),
        "missed_run": _night(today, "missed", _NORMAL_DAILY),
        "period_soon": _night(sunday, "done", _NORMAL_DAILY,
                              cycle={"phase": "luteal", "period_expected_in_days": 2, "easy_days": 3}),
        "low_recovery": _night(today, "missed", _LOW_DAILY),
        "sunday_review": _night(sunday, "done", _NORMAL_DAILY),
        "skipped_too_busy": _night(today, "skipped", _NORMAL_DAILY, skip_reason="too-busy"),
        "skipped_not_up_to_it": _night(today, "skipped", _NORMAL_DAILY, skip_reason="not-up-to-it"),
        "skipped_injury": _night(today, "skipped", _NORMAL_DAILY, skip_reason="injury"),
        "back_after_break": _night(today, "done", _NORMAL_DAILY, back_from_break=True),
        "missed_hard_friday": _night(friday, "missed", _NORMAL_DAILY,
                                     cycle={"phase": "follicular", "period_expected_in_days": 14},
                                     today_session=("intervals", "Intervals 5 × 1 min", 35), week=_FRIDAY_WEEK),
        "period_soon_low_hrv": _night(wednesday, "done", _LOW_HRV_ONLY_DAILY,
                                      cycle={"phase": "luteal", "period_expected_in_days": 2}),
        "low_sleep_hrv_two_nights": _night(today, "done", _LOW_TWO_NIGHTS),
    }


def adjust_plan(creds: dict, situation: dict, client=None) -> dict:
    """Ask the planner whether tonight's plan needs changing. Never raises for a failed call.

    Returns {ok, status, error_type?, usage, duration_ms, adjustment?}.
    """
    return ask_claude(creds, lambda planner: planner.adjust_plan(situation), client)


def workout_item(row: dict, start: date) -> dict:
    """A saved run as the coach sees it: {workout_id, date, week (from the plan's `start`), session_type, title,
    duration_min, run_min}, in whole minutes."""
    minutes, run_minutes = planned_minutes(row), planned_run_minutes(row)
    return {"workout_id": row["id"], "date": row["scheduled_date"],
            "week": plan_week(start, date.fromisoformat(row["scheduled_date"])),
            "session_type": row["session_type"] or row["type"], "title": row["title"],
            "duration_min": round(minutes) if minutes is not None else 0,
            "run_min": round(run_minutes) if run_minutes is not None else 0}


def build_situation(database: Database, user_id: str, today: date, comparison: DayComparison,
                    check_in: dict | None = None) -> dict | None:
    """Tonight's data for the planner, or None with no active plan. Only the plan's own upcoming runs (no ad-hoc ones),
    and only what the planner needs: no heart rate or activity ids for unplanned runs. Recovery is the plain-code
    summary of the saved last 7 days (`recovery`), never the raw days; her cycle likewise (`cycle`, from her logged
    period starts: phase and days to her next period, with `easy_days` in the easing window; never a date, never on a
    check-in, absent with no summary). Period life events stay out: their dates are cycle data.
    Carries the plan's `progression` ({name, max_run_min}: how fast it ramps and its run cap), her `heart_rate` values (`read_heart_rate`; None when unset), the plan's weekly split, the rest of the
    plan week past the coming 7 days (and at least the RULE_REACH_DAYS after them: `later_in_plan_week`; on a
    check-in `week_so_far` runs through today) and her saved strength days (`strength_days`, this plan week so far
    to the day after that week ends, or on a check-in to the day after the longest goal shift moves its last run), which
    changes are held to,
    and her ratings (and notes) of done runs in the last 7 days, one-offs included. At night, a run she skipped today
    (in the app) is a today outcome with its `skip_reason`; her other skips from the last 6 days and the coming week,
    and on a check-in today's too, are `skipped_runs`, which the planner can't change. Reasons go to the planner only. A missed-runs check-in passes
    `check_in` (her reason, her missed runs and the goal shifts allowed), which goes in as is. Otherwise, on a night
    before her first run back after a long break, `return_from_break` (`days_off`, `first_run_back`) asks for it eased,
    and `upcoming` runs through the first week back (`first_run_back` + 6) when that ends after the coming 7 days."""
    plan = read_active_plan(database, user_id)
    if plan is None:
        return None
    start = date.fromisoformat(plan["start_date"])

    split = check_weekly_split(plan["days_per_week"], plan["strength_days_per_week"])

    def week(day: str) -> int:
        return plan_week(start, date.fromisoformat(day))

    def item(row: dict) -> dict:
        return workout_item(row, start)

    def held_item(row: dict) -> dict:
        # A workout the planner can't change: only what the weekly rules need (its minutes for a habit plan's
        # longest run per plan week). `_plan_week_minutes` sums only `upcoming`, so these never count as planned time.
        full = item(row)
        return {key: full[key] for key in ("date", "week", "session_type", "duration_min", "run_min")}

    rows = {row["id"]: row for row in read_day_workouts(database, user_id, today.isoformat())}

    def today_counts(outcome) -> bool:
        # The plan's runs, and a run she added once done (a run day like any other); a missed added run stays out.
        plan_id = rows.get(outcome.workout_id, {"plan_id": ""}).get("plan_id")
        return plan_id == plan["id"] or (plan_id is None and outcome.status != "missed")

    today_outcomes = [dict(item(rows[o.workout_id]), status="missed" if o.status == "missed" else "done",
                           actual_min=o.actual_min)
                      for o in comparison.outcomes if today_counts(o)]
    tomorrow, yesterday, window_end = today + timedelta(days=1), today - timedelta(days=1), today + timedelta(days=7)
    # Not on a check-in: its goal shift moves hard runs from `restart_from`, which the easy-only check can't see.
    back = read_return_from_break(database, user_id, today) if check_in is None else None
    if back is not None:  # the coach sees (and eases) the whole first week back, even past the coming 7 days
        window_end = max(window_end, date.fromisoformat(back["first_run_back"]) + timedelta(days=6))
    skipped_runs = []
    for row in read_skipped_workouts(database, user_id, (today - timedelta(days=6)).isoformat(),
                                     window_end.isoformat()):
        if row["plan_id"] != plan["id"]:
            continue
        # Only the nightly coach may move today's skip: a move leaves this row skipped, so a check-in moving it too
        # would make that night's coach (flagged by the skip) offer it again and make it up twice.
        if row["scheduled_date"] == today.isoformat() and check_in is None:
            today_outcomes.append(dict(item(row), status="skipped", actual_min=None, skip_reason=row["skip_reason"]))
        else:
            skipped_runs.append({"date": row["scheduled_date"], "week": week(row["scheduled_date"]),
                                 "session_type": row["session_type"] or row["type"], "reason": row["skip_reason"]})
    upcoming = [item(row) for row in read_planned_workouts(
        database, user_id, tomorrow.isoformat(), window_end.isoformat()) if row["plan_id"] == plan["id"]]
    # The rest of the plan week the coming 7 days end in, for the weekly split: a run moved into next week counts
    # against all of that week, not just the days the planner can change. And always the RULE_REACH_DAYS after the
    # last day it can change (each in its own week, so never in this one's split), even when that day ends a plan
    # week: a run moved onto it can't make three run days in a row with the next week's first two.
    week_end = start + timedelta(weeks=week(window_end.isoformat()), days=-1)
    later_until = max(week_end, window_end + timedelta(days=RULE_REACH_DAYS))
    later_in_plan_week = [
        held_item(row)
        for row in read_planned_workouts(database, user_id, (window_end + timedelta(days=1)).isoformat(),
                                         later_until.isoformat())
        if row["plan_id"] == plan["id"]
    ]
    # This plan week so far for the hard-session cap, and always the RULE_REACH_DAYS before tomorrow (whatever their
    # plan week) for three runs in a row: changes land from tomorrow. Today comes from today's outcomes at night; a
    # check-in runs during the day with none, so today's planned or done runs are held here instead.
    # Each item carries its own week, so last week's run doesn't count in this week's cap. Runs she did without a
    # Cadence entry (done one-offs, no plan) count too: a run from Runna's entry is still a run day.
    week_start = min(plan_week_start(start, today), tomorrow - timedelta(days=RULE_REACH_DAYS))
    held_until = today if check_in is not None else yesterday
    week_so_far = [held_item(row)
                   for row in read_held_workouts(database, user_id, week_start.isoformat(), held_until.isoformat())
                   if row["plan_id"] in (plan["id"], None)]
    # Her saved strength days over the same span plus the day after, which the planner can't change: a run never goes
    # next to a leg day, even one the day after the last day a run can move to. On a check-in, through the day after
    # the longest goal shift's restart weeks and the day after its last moved run too: a shift doesn't move strength
    # days, so a run it moves must not land on or next to one.
    restart = _restart_facts(database, user_id, plan, today, split.run_days) if check_in is not None else None
    strength_until = week_end + timedelta(days=1)
    if restart is not None:
        longest_shift = timedelta(days=max(GOAL_SHIFT_DAYS))
        strength_until = max(strength_until, date.fromisoformat(restart["restart_from"]) + longest_shift,
                             *(date.fromisoformat(run["date"]) + longest_shift + timedelta(days=1)
                               for run in restart["runs_from_restart"]))
    strength_days = strength_rule_items(database, user_id, plan["id"], start, week_start.isoformat(),
                                        strength_until.isoformat())
    life_events = database.execute(
        "SELECT kind, start_date, end_date FROM life_events WHERE user_id = ? AND start_date <= ?"
        " AND (end_date IS NULL OR end_date >= ?) AND kind != 'period' ORDER BY start_date",
        (user_id, today.isoformat(), today.isoformat()))
    situation = {
        "today": today.isoformat(),
        "is_sunday": today.weekday() == 6,
        "plan_start_date": plan["start_date"],
        "today_outcomes": today_outcomes,
        "week_so_far": week_so_far,
        "upcoming": upcoming,
        "recovery": summarise_recovery(read_daily_signals(
            database, user_id, today - timedelta(days=RECOVERY_WINDOW_DAYS - 1), today), today),
        "life_events": life_events,
        "unplanned_runs": [{"date": run["date"], "sport_name": run["sport_name"], "minutes": run["minutes"]}
                           for run in comparison.unplanned_runs],
        "weekly_split": {"run_days": split.run_days, "strength_days": split.strength_days},
        "heart_rate": read_heart_rate(database, user_id),
        "later_in_plan_week": later_in_plan_week,
        "strength_days": strength_days,
        "recent_feedback": [
            {"date": row["scheduled_date"], "session_type": row["session_type"] or row["type"], "felt": row["felt"],
             "note": row["note"]}
            for row in read_recent_feedback(database, user_id, (today - timedelta(days=6)).isoformat(),
                                            today.isoformat())
        ],
        "skipped_runs": skipped_runs,
        "progression": {"name": plan["progression"], "max_run_min": plan["max_run_min"]},
    }
    cycle = summarise_cycle(read_period_starts(database, user_id), today) if check_in is None else None
    if cycle is not None:
        situation["cycle"] = cycle
    if check_in is not None:
        situation["check_in"] = dict(check_in, **restart)
    if back is not None:
        situation["return_from_break"] = back
    return situation


RESTART_RUN_FALLBACK_MIN = 20  # a restart run's cap on a plan with no planned minutes at all


def _restart_facts(database: Database, user_id: str, plan: dict, today: date, run_days: int) -> dict:
    """What a check-in's restart weeks are held to: the goal shifts allowed (none without a goal date), the first
    day of the next plan week they'd start on, her run days, the longest run of this plan week (each restart
    run's cap) and its total (each restart week's baseline for the plan's progression rule), each in total and running minutes, the dates she
    skipped in the 14 days from there, the runs just before that day (for three run days in a row) and every planned
    run from it with its total and running minutes (they
    move with a shift: three run days in a row, her strength days, which don't move, and each window's planned
    minutes)."""
    start = date.fromisoformat(plan["start_date"])
    restart_from = plan_week_start(start, today) + timedelta(weeks=1)
    week_rows = read_plan_workouts(database, user_id, plan["id"], (restart_from - timedelta(days=7)).isoformat(),
                                   (restart_from - timedelta(days=1)).isoformat())

    def minutes(row: dict) -> tuple[float, float]:  # (total, running): the longest run's ties take the fewer running
        return planned_minutes(row) or 0, planned_run_minutes(row) or 0

    week_minutes = [minutes(row) for row in week_rows]
    longest, longest_run = max(week_minutes, key=lambda run: (run[0], -run[1]), default=(0, 0))
    if not longest:  # nothing planned this week: hold restart runs to her shortest run in the plan
        plan_minutes = [minutes(row) for row in read_plan_workouts(
            database, user_id, plan["id"], plan["start_date"], "9999-12-31")]
        longest, longest_run = min((run for run in plan_minutes if run[0]),
                                   default=(RESTART_RUN_FALLBACK_MIN, RESTART_RUN_FALLBACK_MIN))
    # Without a planned minute this week, one such run is the week's baseline: when unsure, hold back.
    week_total = sum(total for total, _ in week_minutes)
    week_total, week_run_total = ((week_total, sum(run for _, run in week_minutes)) if week_total
                                  else (longest, longest_run))
    skipped = read_skipped_workouts(database, user_id, restart_from.isoformat(),
                                    (restart_from + timedelta(days=13)).isoformat())
    before = read_held_workouts(database, user_id, (restart_from - timedelta(days=RULE_REACH_DAYS)).isoformat(),
                                (restart_from - timedelta(days=1)).isoformat())
    moving = read_planned_workouts(database, user_id, restart_from.isoformat(), "9999-12-31")
    return {
        "allowed_goal_shift_days": list(GOAL_SHIFT_DAYS) if plan["target_date"] else [0],
        "restart_from": restart_from.isoformat(),
        "restart_rules": {"run_days": run_days, "longest_run_min": max(round(longest), 1),
                          "week_total_min": max(round(week_total), 1), "longest_run_run_min": round(longest_run),
                          "week_total_run_min": round(week_run_total)},
        "skipped_dates_in_restart": sorted({row["scheduled_date"] for row in skipped if row["plan_id"] == plan["id"]}),
        "runs_before_restart": [{"workout_id": row["id"], "date": row["scheduled_date"]} for row in before
                                if row["plan_id"] in (plan["id"], None)
                                and (row["session_type"] or row["type"]) not in NON_RUN_SESSION_TYPES],
        "runs_from_restart": [{"date": row["scheduled_date"], "duration_min": round(planned_minutes(row) or 0),
                               "run_min": round(planned_run_minutes(row) or 0)}
                              for row in moving if row["plan_id"] == plan["id"]
                              and (row["session_type"] or row["type"]) not in NON_RUN_SESSION_TYPES],
    }


SAVE_CONFLICT_REASON = "the plan changed while the coach answered"
PAUSED_MEANWHILE_REASON = "the plan was paused while the coach answered"


def _must_still_be_planned(change: dict, today: str) -> bool:
    """Whether saving `change` needs its run still planned: not an add, and not today's missed or skipped run (the
    only change dated today check_adjustment lets through, its replace a no-op by design). That row stays live after
    its move, so only the nightly coach is offered it (`build_situation`), and it saves once a night: never moved
    twice."""
    return change["action"] != "add" and change.get("from_date") != today


def plan_changed_meanwhile(database: Database, user_id: str, plan_id: str, changes: list[dict], today: str,
                           situation: dict, extra_run_days: list[str] = ()) -> bool:
    """Whether her edits since the coach read the week (`situation`) explain a rolled-back save: a run it changes
    isn't planned any more, a day `changes` puts a run on now holds a live plan run it didn't know about
    (one-live-workout-per-day), or a strength day it didn't see is on a day it puts a run on (`changes`, plus
    `extra_run_days`), or a leg day next to one (`_strength_clash_guard`). A run in the coming week the coach read
    doesn't count: a reply that lands on it caused the refusal itself, so the save's error is raised rather than
    skipped as her edit. `extra_run_days` (a check-in's restart runs) count for strength days only: the plan runs
    still on them are the ones its goal shift moves off, not her edits."""
    guarded = [c["workout_id"] for c in changes if _must_still_be_planned(c, today)]
    if guarded and database.execute(
            f"SELECT id FROM workouts WHERE id IN ({', '.join('?' * len(guarded))}) AND status != 'planned' LIMIT 1",
            tuple(guarded)):
        return True
    known = [c["workout_id"] for c in changes if c["workout_id"]] + [i["workout_id"] for i in situation["upcoming"]]
    days = _run_days(changes)
    known_sql = f" AND id NOT IN ({', '.join('?' * len(known))})" if known else ""
    if days and database.execute(
            "SELECT id FROM workouts WHERE user_id = ? AND plan_id IS NOT NULL AND status IN ('planned', 'done')"
            f" AND scheduled_date IN ({', '.join('?' * len(days))}){known_sql} LIMIT 1", (user_id, *days, *known)):
        return True
    days = sorted(set(days) | set(extra_run_days))
    if not days:
        return False
    where, params = strength_clash_where(user_id, plan_id, days, situation["strength_days"])
    return bool(database.execute(f"SELECT id FROM strength_workouts WHERE {where} LIMIT 1", params))


def _run_days(changes: list[dict]) -> list[str]:
    """The days a reply's changes put a run on (ISO, sorted)."""
    return sorted({c["date"] for c in changes if c["action"] != "remove"})


def _strength_clash_guard(user_id: str, plan_id: str, run_days: list[str],
                         seen_strength_days: list[dict]) -> tuple[str, tuple] | None:
    """A coach save's statement that fails its `database.batch` when a strength day the coach didn't see
    (`seen_strength_days`, the week rules' items it read) is on one of `run_days`, or a leg day is next to one
    (`strength_clash_where`): it inserts an adjustment with no `kind`, which the NOT NULL constraint refuses;
    otherwise it inserts nothing. Being a write, it reads under SQLite's one-writer lock, so a strength day she adds
    just before the save is still seen. None when there are no run days."""
    if not run_days:
        return None
    where, params = strength_clash_where(user_id, plan_id, run_days, seen_strength_days)
    return ("INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
            " SELECT ?, ?, ?, NULL, NULL, '', 0, ''"
            f" WHERE EXISTS (SELECT 1 FROM strength_workouts WHERE {where})",
            (str(uuid.uuid4()), user_id, plan_id, *params))


def adjustment_statements(database: Database, user_id: str, plan_id: str, adjustment: dict, now: datetime,
                          today: str, seen_strength_days: list[dict], source: str = "nightly",
                          extra_run_days: list[str] = ()) -> list[tuple[str, tuple]]:
    """A checked adjustment's statements for one `database.batch`: one `adjustments` row per change (from `source`:
    'nightly' or 'check_in'), the old runs replaced (today's missed or skipped run keeps its status), then the new
    runs. Empty when it changes nothing and `extra_run_days` (a check-in's restart runs, saved alongside) is empty.

    All or nothing: each replaced run (other than today's missed or skipped one, `today` ISO) must still be planned,
    else its `guarded_adjustment_insert` fails the whole batch (she skipped or moved it in the app meanwhile). The
    last statement, `_strength_clash_guard`, fails it too when a strength day not in `seen_strength_days` is on a day
    the reply (or `extra_run_days`) puts a run on, or a leg day next to one (she added it in the app meanwhile)."""
    changes = [] if adjustment["no_change"] else adjustment["changes"]
    guard = _strength_clash_guard(user_id, plan_id, sorted(set(_run_days(changes)) | set(extra_run_days)),
                                  seen_strength_days)
    if not changes:
        return [guard] if guard else []
    created_at, bands = utc_stamp(now), heart_rate_bands(read_heart_rate(database, user_id))
    guarded, inserts = [], []
    for change in changes:
        adjustment_id, action, workout_id = str(uuid.uuid4()), change["action"], change["workout_id"]
        args = (adjustment_id, user_id, plan_id, source, change["kind"], change["reason"], True, created_at)
        if _must_still_be_planned(change, today):  # the guard reads `changes()` of the replace just before it
            guarded += [replace_workout_update(workout_id), guarded_adjustment_insert(*args, expected_changes=1)]
        else:
            guarded.append(adjustment_insert(*args))
            if action != "add":
                guarded.append(replace_workout_update(workout_id))  # a no-op on today's missed or skipped row
        if action == "move":
            row = read_workout_for_copy(database, user_id, workout_id)
            if row is None:  # check_adjustment only lets through this user's workouts
                raise ValueError("a moved workout isn't in the database")
            inserts.append(copied_workout_insert(row, user_id, plan_id, adjustment_id, change["date"],
                                                 change["reason"], created_at))
        elif action in ("add", "modify"):
            inserts.append(planner_workout_insert(change["workout"], user_id, plan_id, adjustment_id, created_at,
                                                  bands))
    return guarded + inserts + ([guard] if guard else [])  # old rows first: the one-live-workout-per-day index


def apply_adjustment(database: Database, user_id: str, plan_id: str, adjustment: dict,
                     now: datetime, today: str, seen_strength_days: list[dict]) -> list[dict]:
    """Save a checked adjustment in one transaction (`adjustment_statements`, all or nothing), rolled back when the
    nightly check saved one since Melbourne midnight or a check-in or pace change did since `now` (when the coach read
    the week).
    Returns each change's {action, kind, from_date, date}."""
    statements = adjustment_statements(database, user_id, plan_id, adjustment, now, today, seen_strength_days)
    if statements:
        database.batch([_fails_if_adjusted_since(
            user_id, {"nightly": _melbourne_midnight(now), "check_in": now, _PACE_CHANGE: now}), *statements])
    return [{key: change[key] for key in ("action", "kind", "from_date", "date")} for change in adjustment["changes"]]


# A pace change's adjustment is an 'app_edit' (the only sources the table allows), told apart from her own app edits
# by its link from `pace_changes`, saved in the same transaction as it.
_PACE_CHANGE = "pace_change"


def _adjusted_since_where(user_id: str, since_by_source: dict[str, datetime]) -> tuple[str, tuple]:
    """A WHERE over `adjustments`: one of the user's saved at or after its source's time (`nightly`, `check_in`, or
    `_PACE_CHANGE`), compared as UTC ISO text, like `created_at`."""
    clauses, params = [], [user_id]
    for source, since in since_by_source.items():
        if source == _PACE_CHANGE:
            clauses.append("(created_at >= ? AND id IN (SELECT adjustment_id FROM pace_changes"
                           " WHERE user_id = ? AND adjustment_id IS NOT NULL))")
            params += [utc_stamp(since), user_id]
        else:
            clauses.append("(source = ? AND created_at >= ?)")
            params += [source, utc_stamp(since)]
    return f"user_id = ? AND ({' OR '.join(clauses)})", tuple(params)


def _adjustment_saved_since(database: Database, user_id: str, since: datetime, sources: tuple[str, ...]) -> bool:
    """Whether an adjustment from one of `sources` (`_adjusted_since_where`'s) was saved at or after `since`."""
    where, params = _adjusted_since_where(user_id, dict.fromkeys(sources, since))
    return bool(database.execute(f"SELECT id FROM adjustments WHERE {where} LIMIT 1", params))


def _fails_if_adjusted_since(user_id: str, since_by_source: dict[str, datetime]) -> tuple[str, tuple]:
    """The first statement of a coach save's `database.batch`: rolls the whole batch back when an adjustment from a
    source in `since_by_source` was saved at or after that source's time (it copies one such row with no `kind`,
    which the NOT NULL constraint refuses); otherwise it inserts nothing. Being a write, it reads under SQLite's
    one-writer lock, so two coach saves can't both pass it, as they can a read before the save."""
    where, params = _adjusted_since_where(user_id, since_by_source)
    return ("INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
            " SELECT id, user_id, plan_id, source, NULL, reason, used_ai, created_at FROM adjustments"
            f" WHERE {where} LIMIT 1", params)


# The coach changes that count as "the plan already changed today" for a check-in and a pace change.
_DAYTIME_SOURCES = ("nightly", "check_in", _PACE_CHANGE)


def not_adjusted_tonight_guard(user_id: str, now: datetime) -> tuple[str, tuple]:
    """`adjusted_tonight` inside a check-in's or pace change's save: put it first in the batch, which it rolls back
    when the nightly check, a check-in or a pace change saved an adjustment since Melbourne midnight of `now`'s day."""
    return _fails_if_adjusted_since(user_id, dict.fromkeys(_DAYTIME_SOURCES, _melbourne_midnight(now)))


def _melbourne_midnight(now: datetime) -> datetime:
    return datetime.combine(now.astimezone(MELBOURNE).date(), time.min, tzinfo=MELBOURNE)


def adjusted_tonight(database: Database, user_id: str, now: datetime) -> bool:
    """Whether the nightly check, a missed-runs check-in or a pace change already saved an adjustment since midnight
    (Melbourne) of `now`'s day. The check-in's and pace change's guard: neither can start or save once the plan
    changed that day."""
    return _adjustment_saved_since(database, user_id, _melbourne_midnight(now), _DAYTIME_SOURCES)


def nightly_adjusted_tonight(database: Database, user_id: str, now: datetime) -> bool:
    """Whether the nightly check already saved an adjustment since midnight (Melbourne) of `now`'s day."""
    return _adjustment_saved_since(database, user_id, _melbourne_midnight(now), ("nightly",))


def planner_skip_reason(database: Database, user_id: str, now: datetime | None = None) -> str | None:
    """Why tonight's planner call is skipped ('already adjusted tonight' or 'no active plan'), or None. Only the
    nightly check's own change holds the night: a check-in earlier today doesn't (the coach sees the changed plan).
    A check-in still running doesn't either: it may fail, and the first change saved wins (`adjust_tonight`).
    Read-only."""
    now = now or datetime.now(timezone.utc)
    if nightly_adjusted_tonight(database, user_id, now):
        return "already adjusted tonight"
    if read_active_plan(database, user_id) is None:
        return "no active plan"
    return None


@dataclass
class AdjustmentOutcome:
    ok: bool
    status: str  # "ok", "skipped", "situation_error" or the planner's failure status
    changes: list[dict] = field(default_factory=list)  # {action, kind, from_date, date}: no reasons
    skipped_reason: str | None = None
    error_type: str | None = None  # the failed step's error type name only


def adjust_tonight(database: Database, creds: dict, user_id: str, today: date, comparison: DayComparison,
                   client=None, now: datetime | None = None) -> AdjustmentOutcome:
    """Ask the planner about tonight and save its checked changes. Prints nothing (reasons stay out of the logs).

    Skips (ok) when tonight was already adjusted or there's no active plan, and also when, while the coach answered,
    the plan was paused, a run it changes is no longer planned (she skipped or moved it), or she added a strength day
    on a day it puts a run on, or a leg day next to one: nothing is saved then
    and the nightly check still syncs the watch. Not ok when tonight's data can't be
    read from the database (no COROS call here: recovery comes from the saved daily signals) or the planner fails:
    nothing is saved then.
    """
    now = now or datetime.now(timezone.utc)
    skip = planner_skip_reason(database, user_id, now)
    if skip:
        return AdjustmentOutcome(True, "skipped", skipped_reason=skip)
    try:
        situation = build_situation(database, user_id, today, comparison)
    except Exception as error:  # the database read: the type only, its text may hold connection details
        return AdjustmentOutcome(False, "situation_error", error_type=type(error).__name__)
    if situation is None:
        return AdjustmentOutcome(True, "skipped", skipped_reason="no active plan")
    result = adjust_plan(creds, situation, client)
    if not result["ok"]:
        return AdjustmentOutcome(False, result["status"], error_type=result.get("error_type"))
    asked_on_break = "return_from_break" in situation  # once per resume: a valid "no change" isn't asked again
    # A check-in or pace change can save while the coach answers (minutes): the first one saved wins. `now` was taken
    # before build_situation read the week (and is cut to the second like created_at), so a check-in saved in that same
    # second counts as a mid-answer conflict: the cautious choice. A check-in from earlier today doesn't.
    def adjusted_meanwhile() -> bool:
        return nightly_adjusted_tonight(database, user_id, now) or _adjustment_saved_since(
            database, user_id, now, _DAYTIME_SOURCES)

    if adjusted_meanwhile():
        if asked_on_break:
            mark_break_coach_asked(database, user_id, now)
        return AdjustmentOutcome(True, "skipped", skipped_reason="already adjusted tonight")
    plan = read_active_plan(database, user_id)
    if plan is None:
        return AdjustmentOutcome(True, "skipped", skipped_reason=PAUSED_MEANWHILE_REASON)
    try:
        changes = apply_adjustment(database, user_id, plan["id"], result["adjustment"], now, today.isoformat(),
                                   situation["strength_days"])
    except (sqlite3.IntegrityError, TursoSqlError):  # rolled back: a save meanwhile or her edit, else a real failure
        if adjusted_meanwhile():  # a check-in saved between the check above and this save
            if asked_on_break:
                mark_break_coach_asked(database, user_id, now)
            return AdjustmentOutcome(True, "skipped", skipped_reason=SAVE_CONFLICT_REASON)
        if plan_changed_meanwhile(database, user_id, plan["id"], result["adjustment"]["changes"], today.isoformat(),
                                  situation):
            return AdjustmentOutcome(True, "skipped", skipped_reason=SAVE_CONFLICT_REASON)
        raise
    if asked_on_break:
        mark_break_coach_asked(database, user_id, now)
    return AdjustmentOutcome(True, "ok", changes)


def format_adjustment(result: dict) -> str:
    if not result.get("ok"):
        return format_failure("No decision", result)
    adjustment = result["adjustment"]
    lines = []
    if adjustment.get("no_change"):
        lines.append("No change")
    for change in adjustment.get("changes", []):
        lines.append(f"{change.get('action')} {change.get('kind')} "
                     f"{change.get('from_date') or '-'} → {change.get('date')}  {change.get('workout_id') or ''}")
        if change.get("workout"):
            lines += format_workout_lines(change["workout"])
        lines.append(f"  why: {change.get('reason')}")
    lines.append(f"Summary: {adjustment.get('summary')}")
    usage = result.get("usage") or {}
    lines.append(
        f"(tokens in/out: {usage.get('input_tokens')}/{usage.get('output_tokens')}; "
        f"took {result.get('duration_ms')} ms. Nothing was saved.)"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    situations = example_situations(datetime.now(MELBOURNE).date())
    choice = argv[0] if argv else None
    if choice != "all" and choice not in situations:
        print(f"Pick an example night, or all: {', '.join(situations)}")
        return 2
    creds = fill_from_env(get_secrets(), ("CLAUDE_API_KEY",))
    names = list(situations) if choice == "all" else [choice]
    all_ok = True
    for name in names:
        print(f"\n== {name} ({situations[name]['today']}) ==")
        result = adjust_plan(creds, situations[name])
        print(format_adjustment(result))
        all_ok = all_ok and result["ok"]
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
