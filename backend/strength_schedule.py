"""Change her current plan's strength days a week and session length from the app: new days go on free days from the
earliest change day on, and fewer days take planned ones off from then on (done days stay). Placement is plain code
(no Claude); a new day copies the plan's newest live workout of its focus at the plan's length in the same batch, and
the plan-build Lambda writes the exercises for a focus the plan has none for, and rewrites upcoming unsent days
written for another length (`plan_generation.fill_strength_days`).

Imports only the database, the plan readers and the week rules, so the app server's cold start stays free of COROS
and Claude.
"""

import sqlite3
import uuid
from datetime import date, datetime, timedelta

from backend import coach_limits
from backend.account_logins import gym_login_missing
from backend.db import Database, TursoSqlError
from backend.plan_overview import PlanChangeError, busy_plan_refusal, plan_last_day, read_plan_state
from backend.plan_pause import BUILD_ALLOWANCE, earliest_change_day
from backend.planned_workouts import plan_week_start, runs_only_sql
from backend.plan_validation import strength_run_gap_days
from backend.strength_days import copy_workouts_statement, needs_workout_where, strength_day_insert
from backend.user_time_zone import utc_stamp
from backend.weekly_split import (
    STRENGTH_GOALS, WeeklySplit, WeeklySplitError, check_weekly_split, first_week_split, is_session_minutes,
)

STRENGTH_TITLES = {"legs": "Leg strength", "upper_core": "Upper body & core strength"}
WHY_TODAY = "Added when you changed your strength days."
ADDED_WEEK_WHY_TODAY = "Added with the weeks your goal date moved back."
_RUN_STATUSES = ("planned", "done", "missed", "skipped")  # a skipped run day is a rest she chose: never a candidate


class StrengthDaysError(PlanChangeError):
    """A strength-days change that can't be made."""


def _next_to(day: date) -> set[date]:
    return {day - timedelta(days=1), day + timedelta(days=1)}


def plan_strength_change(first_week: date, strength_days: int, first_day: date, last_day: date, run_days: set[date],
                         strength_rows: list[dict], week_caps: dict[date, int] | None = None) -> dict:
    """Which strength days to add and which planned ones to replace so each plan week from `first_week` (the Monday
    of first_day's plan week) to last_day holds `strength_days` (planned, done and skipped ones count), or the count
    `week_caps` gives its Monday (a mid-week start's short week 1: its share, `first_week_split`).

    New days go only on days from first_day to last_day with no run (`run_days`) and no strength day, preferring days
    not next to another strength day, then the earliest. A new day is legs only when neither neighbour is a run or a
    leg day and the week has no more leg days than upper/core days; else upper/core. Fewer: the week's latest planned
    days from first_day on are replaced. Returns {inserts: [{date, focus}], replaced_ids, weeks_short}.
    """
    taken = {date.fromisoformat(row["scheduled_date"]): row for row in strength_rows}

    def is_leg_day(day: date) -> bool:
        return day in taken and taken[day]["focus"] == "legs" and taken[day]["status"] != "skipped"

    inserts, replaced_ids, weeks_short = [], [], 0
    week = first_week
    while week <= last_day:
        days = [week + timedelta(days=offset) for offset in range(7)]
        week_rows = [taken[day] for day in days if day in taken]
        target = (week_caps or {}).get(week, strength_days)
        if len(week_rows) > target:
            removable = [row for row in week_rows if row["status"] == "planned"
                         and date.fromisoformat(row["scheduled_date"]) >= first_day]
            removable.sort(key=lambda row: row["scheduled_date"], reverse=True)
            replaced_ids += [row["id"] for row in removable[:len(week_rows) - target]]
        for _ in range(target - len(week_rows)):
            free = [day for day in days if first_day <= day <= last_day and day not in run_days and day not in taken]
            if not free:
                weeks_short += 1
                break
            day = min(free, key=lambda d: (bool(_next_to(d) & taken.keys()), d))
            week_legs = sum(row["focus"] == "legs" for row in week_rows)
            next_to_run_or_legs = any(d in run_days or is_leg_day(d) for d in _next_to(day))
            focus = "legs" if not next_to_run_or_legs and week_legs <= len(week_rows) - week_legs else "upper_core"
            taken[day] = {"scheduled_date": day.isoformat(), "focus": focus, "status": "planned"}
            week_rows.append(taken[day])
            inserts.append({"date": day.isoformat(), "focus": focus})
        week += timedelta(weeks=1)
    return {"inserts": inserts, "replaced_ids": replaced_ids, "weeks_short": weeks_short}


def _strength_insert(user_id: str, plan_id: str, day: str, focus: str, created_at: str,
                     why_today: str = WHY_TODAY) -> tuple[str, tuple]:
    """A new strength day whose status is NULL (failing the whole batch) when a run is now on its day, or next to it
    for a leg day: a run moved or added there since the read."""
    reach = strength_run_gap_days(focus)
    around = date.fromisoformat(day)
    return strength_day_insert(
        user_id, plan_id, day, focus, STRENGTH_TITLES[focus], why_today, created_at,
        status_sql="CASE WHEN NOT EXISTS (SELECT 1 FROM workouts WHERE user_id = ? AND status IN ('planned', 'done')"
                   f" AND {runs_only_sql()} AND scheduled_date BETWEEN ? AND ?) THEN 'planned' END",
        status_args=(user_id, (around - timedelta(days=reach)).isoformat(),
                     (around + timedelta(days=reach)).isoformat()))


def _read_runs_and_strength_days(database: Database, user_id: str, plan_id: str, reach_from: str, strength_from: str,
                                 reach_to: str) -> tuple[set[date], list[dict]]:
    """In one call: the days with a run (hers or the plan's) from reach_from to reach_to, and the plan's live (not
    replaced) strength days {id, scheduled_date, focus, status} from strength_from to reach_to, by date."""
    rows = database.execute(
        "SELECT 'run' AS kind, NULL AS id, scheduled_date, NULL AS focus, NULL AS status, NULL AS created_at"
        " FROM workouts WHERE user_id = ? AND (plan_id = ? OR plan_id IS NULL)"
        f" AND status IN ({', '.join('?' * len(_RUN_STATUSES))}) AND {runs_only_sql()} AND scheduled_date BETWEEN ? AND ?"
        " UNION ALL SELECT 'strength', id, scheduled_date, focus, status, created_at FROM strength_workouts"
        " WHERE user_id = ? AND plan_id = ? AND status != 'replaced' AND scheduled_date BETWEEN ? AND ?"
        " ORDER BY scheduled_date, created_at, id",
        (user_id, plan_id, *_RUN_STATUSES, reach_from, reach_to, user_id, plan_id, strength_from, reach_to))
    runs = {date.fromisoformat(row["scheduled_date"]) for row in rows if row["kind"] == "run"}
    strength = [{key: row[key] for key in ("id", "scheduled_date", "focus", "status")}
                for row in rows if row["kind"] == "strength"]
    return runs, strength


def added_weeks_strength_statements(database: Database, user_id: str, plan: dict, first_added_day: date,
                                    new_last_day: date, run_days: set[date], created_at: str) -> list[tuple[str, tuple]]:
    """The strength days for the weeks a goal-date move adds (a pace change's or a check-in's), first_added_day (a
    plan-week Monday) to new_last_day, as statements for that move's save batch: the plan's strength days a week,
    placed as `plan_strength_change` places them around `run_days` (the save's runs, not yet in the database) and
    the runs already saved there, each copying the plan's newest live workout of its focus at the plan's length (none:
    the worker starts the fill job, `plan_generation_runs.run_coach_job`). Place them after the save's clash guards, which mustn't
    count them. One read; none with no strength days a week."""
    if not plan["strength_days_per_week"]:
        return []
    reach_from = (first_added_day - timedelta(days=1)).isoformat()
    saved_runs, strength_rows = _read_runs_and_strength_days(database, user_id, plan["id"], reach_from, reach_from,
                                                             (new_last_day + timedelta(days=1)).isoformat())
    change = plan_strength_change(first_added_day, plan["strength_days_per_week"], first_added_day, new_last_day,
                                  saved_runs | run_days, strength_rows)
    return [_strength_insert(user_id, plan["id"], item["date"], item["focus"], created_at, ADDED_WEEK_WHY_TODAY)
            for item in change["inserts"]]


def change_strength_days(database: Database, user_id: str, strength_days: int, now: datetime,
                         session_minutes: int | None = None, strength_goal: str | None = None, *,
                         limits_exempt: bool) -> dict:
    """Set her active plan's strength days a week (and, when given, its session length and strength goal) and place or
    remove days to match, saved in one batch.

    Raises StrengthDaysError (nothing saved): `no_active_plan` (none, or paused), `bad_count` (outside 0 up to what
    leaves a rest day), `bad_minutes` (a length not in `STRENGTH_SESSION_MINUTES`), `bad_goal` (not in
    `STRENGTH_GOALS`), `gym_not_connected` (strength days without a Speediance login; 0 is always allowed),
    `plan_building`, `check_in_running`, `pace_change_running`, or `plan_changed` (a run landed on a new day meanwhile).
    A new goal shapes only workouts written from now on: days that have one keep it (the app sets it with the plan's
    first strength days, when there are none).
    New days copy the plan's newest live workout of their focus at the plan's (new) length. Three database calls: the
    plan with her time zone and its refusals, its runs and strength days, and the save (which also reads
    `fillNeeded`). Returns {planId, added, removed, weeksShort, firstDay, fillNeeded, sessionMinutes, lengthChanged}:
    `fillNeeded` while any planned day still has no exercises (a focus the plan has none for), or a day from firstDay
    on not yet sent to the GM2 holds a workout for another length (it keeps it until
    `plan_generation.fill_strength_days` rewrites it), and `claimId`: the place a change that needs the fill claims in
    the same batch unless she's exempt (`coach_limits`; release it if the fill can't start). Raises
    `coach_limits.LimitReached` (nothing saved) when a limit stops a change that needs the fill.
    """
    plan = read_plan_state(database, user_id, now)
    if plan is None:
        raise StrengthDaysError("no_active_plan")
    today = plan["today"]
    try:
        check_weekly_split(plan["days_per_week"], strength_days)
    except WeeklySplitError:
        raise StrengthDaysError("bad_count") from None
    if session_minutes is not None and not is_session_minutes(session_minutes):
        raise StrengthDaysError("bad_minutes")
    if strength_goal is not None and strength_goal not in STRENGTH_GOALS:
        raise StrengthDaysError("bad_goal")
    if gym_login_missing(plan["connected_services"], strength_days):
        raise StrengthDaysError("gym_not_connected")
    if code := busy_plan_refusal(plan):
        raise StrengthDaysError(code)

    start = date.fromisoformat(plan["start_date"])
    # The hour's margin, as a plan build: a change from 21:00 can't be sure to reach tonight's 22:00 GM2 send.
    # Never before the plan's first day (a plan built ahead, or one starting mid-week). The fill job rewrites from the
    # same day.
    first_plan_day = date.fromisoformat(plan["first_day"])
    first_day = max(earliest_change_day(now + BUILD_ALLOWANCE, today), first_plan_day)
    last_day = plan_last_day(plan["start_date"], plan["weeks_total"], plan["last_run_day"])
    reach_from, reach_to = (first_day - timedelta(days=1)).isoformat(), (last_day + timedelta(days=1)).isoformat()
    # Strength days from first_day's whole week (the days she already has count), plus the day before (a leg day).
    first_week = plan_week_start(start, first_day)
    strength_from = first_week - timedelta(days=1)
    runs, strength_rows = _read_runs_and_strength_days(database, user_id, plan["id"], reach_from,
                                                       strength_from.isoformat(), reach_to)
    # A mid-week start's short week 1 holds only its share, as the new plan's checks held it (a Monday start: all).
    week_caps = {start: first_week_split(WeeklySplit(plan["days_per_week"], strength_days), first_plan_day).strength_days}
    change = plan_strength_change(first_week, strength_days, first_day, last_day, runs, strength_rows, week_caps)

    created_at = utc_stamp(now)
    # First, so the new days below copy only a workout written for the new length.
    saved_minutes = plan["strength_session_minutes"] if session_minutes is None else session_minutes
    statements = [("UPDATE plans SET strength_days_per_week = ?, strength_session_minutes = ?,"
                   " strength_goal = COALESCE(?, strength_goal) WHERE id = ?",
                   (strength_days, saved_minutes, strength_goal, plan["id"]))]
    statements += [("UPDATE strength_workouts SET status = 'replaced' WHERE id = ? AND status = 'planned'", (row_id,))
                   for row_id in change["replaced_ids"]]
    statements += [_strength_insert(user_id, plan["id"], item["date"], item["focus"], created_at)
                   for item in change["inserts"]]
    # Then every day that needs a workout copies one of the plan's length when there is one (switching back to a
    # length needs no coach call), and, last, whether any planned day of the plan (past ones too) still has no
    # exercises, or an unsent one from first_day on was written for another length: only those start the fill job.
    statements.append(copy_workouts_statement(plan["id"], first_day.isoformat()))
    needs_sql, needs_args = needs_workout_where(plan["id"], first_day.isoformat())
    needed_sql = f"EXISTS (SELECT 1 FROM strength_workouts WHERE {needs_sql})"
    claim_id = str(uuid.uuid4())
    try:  # one transaction: a failure saves nothing; only a change that will ask the coach claims a place
        [saved] = coach_limits.save_with_claim(
            database, statements, claim_id, user_id, "strength_fill", now, limits_exempt=limits_exempt,
            read=(f"SELECT {needed_sql} AS needed", needs_args), when_sql=needed_sql, when_args=needs_args)
    except (sqlite3.IntegrityError, TursoSqlError):
        raise StrengthDaysError("plan_changed") from None
    return {"planId": plan["id"], "added": len(change["inserts"]), "removed": len(change["replaced_ids"]),
            "weeksShort": change["weeks_short"], "firstDay": first_day.isoformat(), "fillNeeded": bool(saved["needed"]),
            "sessionMinutes": saved_minutes, "lengthChanged": saved_minutes != plan["strength_session_minutes"],
            "claimId": claim_id}

