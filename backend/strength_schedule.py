"""Change her current plan's strength days a week from the app: new days go on free days from the earliest change day
on, and fewer days take planned ones off from then on (done days stay). Placement is plain code (no Claude); a new
day copies the plan's newest live workout of its focus in the same batch, and the plan-build Lambda writes the
exercises only for a focus the plan has none for (`plan_generation.fill_strength_days`).

Imports only the database, the plan readers and the week rules, so the app server's cold start stays free of COROS
and Claude.
"""

import sqlite3
from datetime import date, datetime, timedelta

from backend import check_in, plan_generation_runs
from backend.db import Database, TursoSqlError
from backend.plan_generation_runs import utc_stamp
from backend.plan_overview import last_plan_day
from backend.plan_pause import BUILD_ALLOWANCE, earliest_change_day
from backend.planned_workouts import plan_week_start, read_active_plan
from backend.plan_validation import strength_run_gap_days
from backend.strength_days import has_days_without_exercises, read_strength_days, strength_day_insert
from backend.weekly_split import WeeklySplitError, check_weekly_split

STRENGTH_TITLES = {"legs": "Leg strength", "upper_core": "Upper body & core strength"}
WHY_TODAY = "Added when you changed your strength days."
_RUN_STATUSES = ("planned", "done", "missed", "skipped")  # a skipped run day is a rest she chose: never a candidate


class StrengthDaysError(ValueError):
    """A change that can't be made; `code` is fixed text the app maps to a message."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _next_to(day: date) -> set[date]:
    return {day - timedelta(days=1), day + timedelta(days=1)}


def plan_strength_change(first_week: date, strength_days: int, first_day: date, last_day: date, run_days: set[date],
                         strength_rows: list[dict]) -> dict:
    """Which strength days to add and which planned ones to replace so each plan week from `first_week` (the Monday
    of first_day's plan week) to last_day holds `strength_days` (planned, done and skipped ones count).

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
        if len(week_rows) > strength_days:
            removable = [row for row in week_rows if row["status"] == "planned"
                         and date.fromisoformat(row["scheduled_date"]) >= first_day]
            removable.sort(key=lambda row: row["scheduled_date"], reverse=True)
            replaced_ids += [row["id"] for row in removable[:len(week_rows) - strength_days]]
        for _ in range(strength_days - len(week_rows)):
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


def _strength_insert(user_id: str, plan_id: str, day: str, focus: str, created_at: str) -> tuple[str, tuple]:
    """A new strength day whose status is NULL (failing the whole batch) when a run is now on its day, or next to it
    for a leg day: a run moved or added there since the read."""
    reach = strength_run_gap_days(focus)
    around = date.fromisoformat(day)
    return strength_day_insert(
        user_id, plan_id, day, focus, STRENGTH_TITLES[focus], WHY_TODAY, created_at,
        status_sql="CASE WHEN NOT EXISTS (SELECT 1 FROM workouts WHERE user_id = ? AND status IN ('planned', 'done')"
                   " AND scheduled_date BETWEEN ? AND ?) THEN 'planned' END",
        status_args=(user_id, (around - timedelta(days=reach)).isoformat(),
                     (around + timedelta(days=reach)).isoformat()),
        copy_focus_workout=True)


def change_strength_days(database: Database, user_id: str, strength_days: int, today: date, now: datetime) -> dict:
    """Set her active plan's strength days a week and place or remove days to match, saved in one batch.

    Raises StrengthDaysError (nothing saved): `no_active_plan` (none, or paused), `bad_count` (outside 0 up to what
    leaves a rest day), `plan_building`, `check_in_running`, or `plan_changed` (a run landed on a new day meanwhile).
    New days copy the plan's newest live workout of their focus. Returns {planId, added, removed, weeksShort,
    firstDay, fillNeeded}: `fillNeeded` while any planned day still has no exercises (a focus the plan has none for).
    """
    plan = read_active_plan(database, user_id)
    if plan is None:
        raise StrengthDaysError("no_active_plan")
    try:
        check_weekly_split(plan["days_per_week"], strength_days)
    except WeeklySplitError:
        raise StrengthDaysError("bad_count") from None
    if plan_generation_runs.build_running(database, user_id, now):
        raise StrengthDaysError("plan_building")
    if check_in.check_in_running(database, user_id, now):
        raise StrengthDaysError("check_in_running")

    # The hour's margin, as a plan build: a change from 21:00 can't be sure to reach tonight's 22:00 GM2 send.
    # Never before the plan's first day: a plan built ahead starts next Monday.
    start = date.fromisoformat(plan["start_date"])
    first_day = max(earliest_change_day(now + BUILD_ALLOWANCE, today), start)
    last_day = last_plan_day(database, plan)
    reach_from, reach_to = (first_day - timedelta(days=1)).isoformat(), (last_day + timedelta(days=1)).isoformat()
    # Strength days from first_day's whole week (the days she already has count), plus the day before (a leg day).
    first_week = plan_week_start(start, first_day)
    strength_from = first_week - timedelta(days=1)
    runs = database.execute(
        "SELECT scheduled_date FROM workouts WHERE user_id = ? AND (plan_id = ? OR plan_id IS NULL)"
        f" AND status IN ({', '.join('?' * len(_RUN_STATUSES))}) AND scheduled_date BETWEEN ? AND ?",
        (user_id, plan["id"], *_RUN_STATUSES, reach_from, reach_to))
    strength_rows = read_strength_days(database, user_id, plan["id"], strength_from.isoformat(), reach_to,
                                       statuses=("planned", "done", "skipped"))
    change = plan_strength_change(first_week, strength_days, first_day, last_day,
                                  {date.fromisoformat(row["scheduled_date"]) for row in runs}, strength_rows)

    created_at = utc_stamp(now)
    statements = [("UPDATE plans SET strength_days_per_week = ? WHERE id = ?", (strength_days, plan["id"]))]
    statements += [("UPDATE strength_workouts SET status = 'replaced' WHERE id = ? AND status = 'planned'", (row_id,))
                   for row_id in change["replaced_ids"]]
    statements += [_strength_insert(user_id, plan["id"], item["date"], item["focus"], created_at)
                   for item in change["inserts"]]
    try:
        database.batch(statements)  # one transaction: a failure saves nothing
    except (sqlite3.IntegrityError, TursoSqlError):
        raise StrengthDaysError("plan_changed") from None
    fill_needed = has_days_without_exercises(database, plan["id"])
    return {"planId": plan["id"], "added": len(change["inserts"]), "removed": len(change["replaced_ids"]),
            "weeksShort": change["weeks_short"], "firstDay": first_day.isoformat(), "fillNeeded": fill_needed}

