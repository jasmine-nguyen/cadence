"""Change her current plan's strength days a week, session length and strength goal from the app: new days go on free
days from the earliest change day on, and fewer days take planned ones off from then on (done days stay); a goal-only
change (`change_strength_goal`) never adds, removes or moves a day. Placement is plain code (no Claude); a new day
copies the plan's newest live workout of its focus at the plan's length and goal in the same batch, and the plan-build
Lambda writes the exercises for a focus the plan has none for, and rewrites upcoming unsent days written for another
length or goal (`plan_generation.fill_strength_days`).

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
from backend.planned_workouts import RUNS_TABLE, fail_batch_unless_exists, plan_week_start
from backend.plan_validation import run_allowed_beside_leg_day
from backend.strength_days import (
    STRENGTH_SQL, STRENGTH_TITLES, beside_leg_refused_sql, copy_workouts_statement, light_legs_id,
    light_legs_source_id, needs_workout_where, newest_legs_sql, strength_day_insert,
)
from backend.strength_progression import try_strength_progression
from backend.user_time_zone import local_today, utc_stamp
from backend.weekly_split import (
    STRENGTH_GOALS, WeeklySplit, WeeklySplitError, check_weekly_split, first_week_split, is_session_minutes,
)

WHY_TODAY = "Added when you changed your strength days."
ADDED_WEEK_WHY_TODAY = "Added with the weeks your goal date moved back."
_RUN_STATUSES = ("planned", "completed", "missed", "skipped")  # a skipped run day is a rest she chose: never a candidate


class StrengthDaysError(PlanChangeError):
    """A strength-days change that can't be made."""


def _next_to(day: date) -> set[date]:
    return {day - timedelta(days=1), day + timedelta(days=1)}


def _beside_run(day: date, runs: dict[date, str | None]) -> bool:
    return bool(_next_to(day) & runs.keys())


def plan_strength_change(first_week: date, strength_days: int, first_day: date, last_day: date,
                         runs: dict[date, str | None], strength_rows: list[dict],
                         week_caps: dict[date, int] | None = None, light_leg_copy: bool = False) -> dict:
    """Which strength days to add and which planned ones to replace so each plan week from `first_week` (the Monday
    of first_day's plan week) to last_day holds `strength_days` (planned, done and skipped ones count), or the count
    `week_caps` gives its Monday (a mid-week start's short week 1: its share, `first_week_split`).

    New days go only on days from first_day to last_day with no run (`runs`: day → its session type) and no strength
    day, preferring days not next to another strength day, then days whose next day has no run, then the earliest. A
    new day is legs only when neither neighbour is a leg day and the week has no more leg days than upper/core days,
    and either no neighbour is a run, or, with `light_leg_copy` (the plan has a light leg workout to copy), every
    neighbouring run is an easy run or walk-run and no other leg day that week has a run beside it; else upper/core.
    Fewer: the week's latest planned days from first_day on are replaced.
    Returns {inserts: [{date, focus}], replaced_ids, weeks_short}.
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
            free = [day for day in days if first_day <= day <= last_day and day not in runs and day not in taken]
            if not free:
                weeks_short += 1
                break
            day = min(free, key=lambda d: (bool(_next_to(d) & taken.keys()), d + timedelta(days=1) in runs, d))
            week_legs = sum(row["focus"] == "legs" for row in week_rows)
            legs_allowed = (week_legs <= len(week_rows) - week_legs
                            and not any(is_leg_day(d) for d in _next_to(day))
                            and (not _beside_run(day, runs)
                                 or (light_leg_copy
                                     and all(run_allowed_beside_leg_day(runs[d]) for d in _next_to(day) if d in runs)
                                     and not any(is_leg_day(date.fromisoformat(row["scheduled_date"]))
                                                 and _beside_run(date.fromisoformat(row["scheduled_date"]), runs)
                                                 for row in week_rows))))
            focus = "legs" if legs_allowed else "upper_core"
            taken[day] = {"scheduled_date": day.isoformat(), "focus": focus, "status": "planned"}
            week_rows.append(taken[day])
            inserts.append({"date": day.isoformat(), "focus": focus})
        week += timedelta(weeks=1)
    return {"inserts": inserts, "replaced_ids": replaced_ids, "weeks_short": weeks_short}


def _strength_insert(user_id: str, plan_id: str, day: str, focus: str, created_at: str,
                     why_today: str = WHY_TODAY, runs: dict[date, str | None] | None = None,
                     leg_copy_id: str | None = None) -> tuple[str, tuple]:
    """A new strength day whose status is NULL (failing the whole batch) when a run is now on its day, or next to it
    for a leg day: a run moved or added there since the read. A leg day placed beside one of `runs` (the runs read)
    copies the light leg workout `leg_copy_id` instead, and then allows an easy run or walk-run beside it, as long as
    that workout is still live."""
    around = date.fromisoformat(day)
    before, after = (around - timedelta(days=1)).isoformat(), (around + timedelta(days=1)).isoformat()
    run_sql = f"SELECT 1 FROM {RUNS_TABLE} WHERE user_id = ? AND status IN ('planned', 'completed')"
    if focus == "legs" and leg_copy_id and _beside_run(around, runs or {}):
        return strength_day_insert(
            user_id, plan_id, day, focus, STRENGTH_TITLES[focus], why_today, created_at,
            status_sql=f"CASE WHEN NOT EXISTS ({run_sql} AND (scheduled_date = ? OR (scheduled_date IN (?, ?)"
                       f" AND {beside_leg_refused_sql()})))"
                       " AND EXISTS (SELECT 1 FROM workouts src WHERE src.id = ? AND src.status != 'replaced'"
                       " AND src.steps_json IS NOT NULL) THEN 'planned' END",
            status_args=(user_id, day, before, after, leg_copy_id), source_workout_id=leg_copy_id)
    first, last = (before, after) if focus == "legs" else (day, day)
    return strength_day_insert(
        user_id, plan_id, day, focus, STRENGTH_TITLES[focus], why_today, created_at,
        status_sql=f"CASE WHEN NOT EXISTS ({run_sql} AND scheduled_date BETWEEN ? AND ?) THEN 'planned' END",
        status_args=(user_id, first, last))


def _read_runs_and_strength_days(database: Database, user_id: str, plan_id: str, reach_from: str, strength_from: str,
                                 reach_to: str, session_minutes: int | None = None, strength_goal: str | None = None,
                                 ) -> tuple[dict[date, str | None], list[dict], str | None]:
    """In one call: the days with a run (hers or the plan's) from reach_from to reach_to with its session type (one
    a leg day may not sit beside wins a day with two), the plan's live (not replaced) strength days {id,
    scheduled_date, focus, status} from strength_from to reach_to, by date, and the plan's light leg workout for
    `session_minutes` and `strength_goal` (None: the plan's own; `light_legs_id`)."""
    legs_sql, legs_args = newest_legs_sql(plan_id, session_minutes, strength_goal)
    rows = database.execute(
        "SELECT 'run' AS kind, NULL AS id, scheduled_date, session_type AS focus, NULL AS status, NULL AS created_at,"
        " NULL AS legs_id, NULL AS legs_steps"
        f" FROM {RUNS_TABLE} WHERE user_id = ? AND (plan_id = ? OR plan_id IS NULL)"
        f" AND status IN ({', '.join('?' * len(_RUN_STATUSES))}) AND scheduled_date BETWEEN ? AND ?"
        " UNION ALL SELECT 'strength', id, scheduled_date, session_type, status, created_at, NULL, NULL FROM workouts"
        f" WHERE {STRENGTH_SQL} AND user_id = ? AND plan_id = ? AND status != 'replaced' AND scheduled_date BETWEEN ? AND ?"
        f" UNION ALL SELECT 'legs', NULL, NULL, NULL, NULL, NULL, {legs_sql}"
        " ORDER BY scheduled_date, created_at, id",
        (user_id, plan_id, *_RUN_STATUSES, reach_from, reach_to, user_id, plan_id, strength_from, reach_to,
         *legs_args))
    runs = {}
    for row in rows:
        day = row["kind"] == "run" and date.fromisoformat(row["scheduled_date"])
        if day and (day not in runs or run_allowed_beside_leg_day(runs[day])):
            runs[day] = row["focus"]
    strength = [{key: row[key] for key in ("id", "scheduled_date", "focus", "status")}
                for row in rows if row["kind"] == "strength"]
    [legs] = [row for row in rows if row["kind"] == "legs"]
    return runs, strength, light_legs_id(legs)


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
    saved_runs, strength_rows, leg_copy_id = _read_runs_and_strength_days(
        database, user_id, plan["id"], reach_from, reach_from, (new_last_day + timedelta(days=1)).isoformat())
    # The save's own runs aren't read: their kind counts as unknown, so no leg day goes beside one.
    runs = {**saved_runs, **{day: None for day in run_days}}
    change = plan_strength_change(first_added_day, plan["strength_days_per_week"], first_added_day, new_last_day,
                                  runs, strength_rows, light_leg_copy=leg_copy_id is not None)
    return [_strength_insert(user_id, plan["id"], item["date"], item["focus"], created_at, ADDED_WEEK_WHY_TODAY,
                             runs, leg_copy_id)
            for item in change["inserts"]]


def _first_change_day(plan: dict, now: datetime) -> date:
    """The first day a strength change touches: the earliest change day with an hour's margin, as a plan build (a
    change from 21:00 can't be sure to reach tonight's 22:00 GM2 send), never before the plan's first day (a plan
    built ahead, or one starting mid-week). The fill job rewrites from the same day."""
    return max(earliest_change_day(now + BUILD_ALLOWANCE, plan["today"]), date.fromisoformat(plan["first_day"]))


def _save_and_claim_fill(database: Database, user_id: str, plan_id: str, statements: list, first_day: date,
                         now: datetime, limits_exempt: bool, legs_source_id: str | None) -> tuple[bool, str]:
    """Save `statements` with, after them, every day that needs a workout copying one of the plan's length and goal
    when there is one (switching back to a length or goal needs no coach call), in one transaction (a failure saves
    nothing). Then whether any planned day of the plan (past ones too) still has no exercises, or an unsent one from
    first_day on was written for another length or goal: only then is a `strength_fill` place claimed, as only those
    start the fill job. A leg day copies only `legs_source_id` (`light_legs_source_id`). After the save, unsent upcoming
    days get her next weights (`try_strength_progression`). Returns (whether the job is needed, the claim's id)."""
    statements = [*statements, copy_workouts_statement(plan_id, first_day.isoformat(), legs_source_id)]
    needs_sql, needs_args = needs_workout_where(plan_id, first_day.isoformat())
    needed_sql = f"EXISTS (SELECT 1 FROM workouts WHERE {needs_sql})"
    claim_id = str(uuid.uuid4())
    [saved] = coach_limits.save_with_claim(
        database, statements, claim_id, user_id, "strength_fill", now, limits_exempt=limits_exempt,
        read=(f"SELECT {needed_sql} AS needed", needs_args), when_sql=needed_sql, when_args=needs_args)
    try_strength_progression(database, user_id, local_today(None, now), "strength change")
    return bool(saved["needed"]), claim_id


def change_strength_days(database: Database, user_id: str, strength_days: int, now: datetime,
                         session_minutes: int | None = None, strength_goal: str | None = None, *,
                         limits_exempt: bool) -> dict:
    """Set her active plan's strength days a week (and, when given, its session length and strength goal) and place or
    remove days to match, saved in one batch.

    Raises StrengthDaysError (nothing saved): `no_active_plan` (none, or paused), `bad_count` (outside 0 up to what
    leaves a rest day), `bad_minutes` (a length not in `STRENGTH_SESSION_MINUTES`), `bad_goal` (not in
    `STRENGTH_GOALS`), `gym_not_connected` (strength days without a Speediance login; 0 is always allowed),
    `plan_building`, `check_in_running`, `pace_change_running`, or `plan_changed` (a run landed on a new day meanwhile).
    The app sets a goal here only with the plan's first strength days; a later one goes through `change_strength_goal`.
    New days copy the plan's newest live workout of their focus at the plan's (new) length and goal. Three database calls:
    the plan with her time zone and its refusals, its runs, strength days and light leg workout, and the save (which
    also reads `fillNeeded`); then her next weights on unsent days (`try_strength_progression`: one call with none to
    set, at most three). Returns {planId, added, removed, weeksShort, firstDay, fillNeeded, sessionMinutes, lengthChanged}:
    `fillNeeded` while any planned day still has no exercises (a focus the plan has none for), or a day from firstDay
    on not yet sent to the GM2 holds a workout for another length or goal (it keeps it until
    `plan_generation.fill_strength_days` rewrites it), and `claimId`: the place a change that needs the fill claims in
    the same batch unless she's exempt (`coach_limits`; release it if the fill can't start). Raises
    `coach_limits.LimitReached` (nothing saved) when a limit stops a change that needs the fill.
    """
    plan = read_plan_state(database, user_id, now)
    if plan is None:
        raise StrengthDaysError("no_active_plan")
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
    first_plan_day = date.fromisoformat(plan["first_day"])
    first_day = _first_change_day(plan, now)
    last_day = plan_last_day(plan["start_date"], plan["weeks_total"], plan["last_run_day"])
    reach_from, reach_to = (first_day - timedelta(days=1)).isoformat(), (last_day + timedelta(days=1)).isoformat()
    # Strength days from first_day's whole week (the days she already has count), plus the day before (a leg day).
    first_week = plan_week_start(start, first_day)
    strength_from = first_week - timedelta(days=1)
    saved_minutes = plan["strength_session_minutes"] if session_minutes is None else session_minutes
    # With the light leg workout for the length and goal the plan has once saved.
    runs, strength_rows, leg_copy_id = _read_runs_and_strength_days(
        database, user_id, plan["id"], reach_from, strength_from.isoformat(), reach_to, saved_minutes, strength_goal)
    # A mid-week start's short week 1 holds only its share, as the new plan's checks held it (a Monday start: all).
    week_caps = {start: first_week_split(WeeklySplit(plan["days_per_week"], strength_days), first_plan_day).strength_days}
    change = plan_strength_change(first_week, strength_days, first_day, last_day, runs, strength_rows, week_caps,
                                  light_leg_copy=leg_copy_id is not None)

    created_at = utc_stamp(now)
    # First, so the new days below copy only a workout written for the new length and goal.
    statements = [("UPDATE plans SET strength_days_per_week = ?, strength_session_minutes = ?,"
                   " strength_goal = COALESCE(?, strength_goal) WHERE id = ?",
                   (strength_days, saved_minutes, strength_goal, plan["id"]))]
    statements += [("UPDATE workouts SET status = 'replaced' WHERE id = ? AND status = 'planned'", (row_id,))
                   for row_id in change["replaced_ids"]]
    statements += [_strength_insert(user_id, plan["id"], item["date"], item["focus"], created_at, runs=runs,
                                    leg_copy_id=leg_copy_id)
                   for item in change["inserts"]]
    try:
        fill_needed, claim_id = _save_and_claim_fill(database, user_id, plan["id"], statements, first_day, now,
                                                     limits_exempt, leg_copy_id)
    except (sqlite3.IntegrityError, TursoSqlError):
        raise StrengthDaysError("plan_changed") from None
    return {"planId": plan["id"], "added": len(change["inserts"]), "removed": len(change["replaced_ids"]),
            "weeksShort": change["weeks_short"], "firstDay": first_day.isoformat(), "fillNeeded": fill_needed,
            "sessionMinutes": saved_minutes, "lengthChanged": saved_minutes != plan["strength_session_minutes"],
            "claimId": claim_id}


def change_strength_goal(database: Database, user_id: str, strength_goal: str, now: datetime, *,
                         limits_exempt: bool) -> dict:
    """Set her active plan's strength goal only: no strength day is added, removed or moved and the session length
    stays, so a phone with old data can't change her days. Upcoming planned days not yet sent to the GM2 (from the
    first change day) copy a workout the plan has for the new goal and length when there is one (no coach call);
    otherwise they keep theirs until `plan_generation.fill_strength_days` rewrites them.

    Raises StrengthDaysError (nothing saved): `bad_goal` (not in `STRENGTH_GOALS`), `no_active_plan` (none, or paused,
    also meanwhile), `plan_building`, `check_in_running` or `pace_change_running`; `coach_limits.LimitReached` when a
    limit stops a change that needs the fill. The same goal again writes nothing. Returns {planId, strengthGoal,
    changed, firstDay, fillNeeded, claimId}: `claimId` is the place a change that needs the fill claimed (None when
    nothing changed; release it if the fill can't start)."""
    if strength_goal not in STRENGTH_GOALS:
        raise StrengthDaysError("bad_goal")
    plan = read_plan_state(database, user_id, now)
    if code := busy_plan_refusal(plan):
        raise StrengthDaysError(code)
    first_day = _first_change_day(plan, now)
    reply = {"planId": plan["id"], "strengthGoal": strength_goal, "firstDay": first_day.isoformat()}
    if strength_goal == plan["strength_goal"]:
        return {**reply, "changed": False, "fillNeeded": False, "claimId": None}
    statements = [
        ("UPDATE plans SET strength_goal = ? WHERE id = ?", (strength_goal, plan["id"])),
        # Paused since the read: nothing is saved.
        fail_batch_unless_exists(user_id, plan["id"], "SELECT 1 FROM plans WHERE id = ? AND status = 'active'",
                                 (plan["id"],)),
    ]
    try:
        fill_needed, claim_id = _save_and_claim_fill(
            database, user_id, plan["id"], statements, first_day, now, limits_exempt,
            light_legs_source_id(database, plan["id"], plan["strength_session_minutes"], strength_goal))
    except (sqlite3.IntegrityError, TursoSqlError):
        raise StrengthDaysError("no_active_plan") from None
    return {**reply, "changed": True, "fillNeeded": fill_needed, "claimId": claim_id}
