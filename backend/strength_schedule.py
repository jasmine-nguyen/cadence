"""Change her current plan's strength days a week from the app: new days go on free days from the earliest change day
on, and fewer days take planned ones off from then on (done days stay). Placement is plain code (no Claude); the
plan-build Lambda then writes the exercises (`plan_generation.fill_strength_days`).

Imports only the database, the plan readers and the week rules, so the app server's cold start stays free of COROS
and Claude.
"""

import sqlite3
import uuid
from datetime import date, datetime, timedelta

from backend import check_in, plan_generation_runs
from backend.db import Database, TursoSqlError
from backend.plan_generation_runs import utc_stamp
from backend.plan_overview import last_plan_day
from backend.plan_pause import BUILD_ALLOWANCE, earliest_change_day
from backend.planned_workouts import plan_week_start, read_active_plan
from backend.strength_days import read_strength_days
from backend.weekly_split import WeeklySplitError, check_weekly_split

STRENGTH_TITLES = {"legs": "Leg strength", "upper_core": "Upper body & core strength"}
WHY_TODAY = "Added when you changed your strength days."
_RUN_STATUSES = ("planned", "done", "missed", "skipped")  # a skipped run day is a rest she chose: never a candidate


class StrengthDaysError(ValueError):
    """A change that can't be made; `code` is fixed text the app maps to a message."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def plan_strength_change(plan: dict, strength_days: int, first_day: date, last_day: date, run_days: set[date],
                         strength_rows: list[dict]) -> dict:
    """Which strength days to add and which planned ones to replace so each plan week overlapping
    [first_day, last_day] holds `strength_days` (planned, done and skipped ones count).

    New days go only on days from first_day to last_day with no run (`run_days`) and no strength day, preferring days
    not next to another strength day, then the earliest. A new day is legs only when neither neighbour is a run or a
    leg day and the week has no more leg days than upper/core days; else upper/core. Fewer: the week's latest planned
    days from first_day on are replaced. Returns {inserts: [{date, focus}], replaced_ids, added, removed, weeks_short}.
    """
    start = date.fromisoformat(plan["start_date"])
    taken = {date.fromisoformat(row["scheduled_date"]): row for row in strength_rows}
    legs = {day for day, row in taken.items() if row["focus"] == "legs" and row["status"] != "skipped"}
    inserts, replaced_ids, weeks_short = [], [], 0
    week = plan_week_start(start, first_day)
    while week <= last_day:
        days = [week + timedelta(days=offset) for offset in range(7)]
        in_week = [taken[day] for day in days if day in taken]
        if len(in_week) > strength_days:
            removable = [row for row in in_week if row["status"] == "planned"
                         and date.fromisoformat(row["scheduled_date"]) >= first_day]
            for row in sorted(removable, key=lambda row: row["scheduled_date"], reverse=True)[
                    :len(in_week) - strength_days]:
                replaced_ids.append(row["id"])
        for _ in range(strength_days - len(in_week)):
            free = [day for day in days if first_day <= day <= last_day and day not in run_days and day not in taken]
            if not free:
                weeks_short += 1
                break
            day = min(free, key=lambda d: (bool({d - timedelta(days=1), d + timedelta(days=1)} & taken.keys()), d))
            neighbours = {day - timedelta(days=1), day + timedelta(days=1)}
            week_rows = [taken[d] for d in days if d in taken]
            week_legs = sum(row["focus"] == "legs" for row in week_rows)
            focus = ("legs" if not neighbours & (run_days | legs) and week_legs <= len(week_rows) - week_legs
                     else "upper_core")
            taken[day] = {"scheduled_date": day.isoformat(), "focus": focus, "status": "planned"}
            if focus == "legs":
                legs.add(day)
            inserts.append({"date": day.isoformat(), "focus": focus})
        week += timedelta(weeks=1)
    return {"inserts": inserts, "replaced_ids": replaced_ids, "added": len(inserts), "removed": len(replaced_ids),
            "weeks_short": weeks_short}


def _strength_insert(user_id: str, plan_id: str, day: str, focus: str, created_at: str) -> tuple[str, tuple]:
    """A new strength day whose status is NULL (failing the whole batch) when a run is now on its day, or next to it
    for a leg day: a run moved or added there since the read."""
    reach = 1 if focus == "legs" else 0
    around = date.fromisoformat(day)
    return (
        "INSERT INTO strength_workouts (id, user_id, plan_id, scheduled_date, focus, title, why_today, status,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, CASE WHEN NOT EXISTS (SELECT 1 FROM workouts WHERE user_id = ?"
        " AND status IN ('planned', 'done') AND scheduled_date BETWEEN ? AND ?) THEN 'planned' END, ?)",
        (str(uuid.uuid4()), user_id, plan_id, day, focus, STRENGTH_TITLES[focus], WHY_TODAY, user_id,
         (around - timedelta(days=reach)).isoformat(), (around + timedelta(days=reach)).isoformat(), created_at),
    )


def change_strength_days(database: Database, user_id: str, strength_days: int, today: date, now: datetime) -> dict:
    """Set her active plan's strength days a week and place or remove days to match, saved in one batch.

    Raises StrengthDaysError (nothing saved): `no_active_plan` (none, or paused), `bad_count` (outside 0 up to what
    leaves a rest day), `plan_building`, `check_in_running`, or `plan_changed` (a run landed on a new day meanwhile).
    Returns {planId, added, removed, weeksShort, firstDay, fillNeeded}: `fillNeeded` when any planned day has no
    exercises.
    """
    plan = read_active_plan(database, user_id)
    if plan is None:
        raise StrengthDaysError("no_active_plan")
    try:
        check_weekly_split(plan["days_per_week"], strength_days)
    except WeeklySplitError:
        raise StrengthDaysError("bad_count") from None
    build = plan_generation_runs.latest_run(database, user_id, now)
    if build and build["status"] == "running":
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
    strength_from = plan_week_start(start, first_day) - timedelta(days=1)
    runs = database.execute(
        "SELECT scheduled_date FROM workouts WHERE user_id = ? AND (plan_id = ? OR plan_id IS NULL)"
        f" AND status IN ({', '.join('?' * len(_RUN_STATUSES))}) AND scheduled_date BETWEEN ? AND ?",
        (user_id, plan["id"], *_RUN_STATUSES, reach_from, reach_to))
    strength_rows = read_strength_days(database, user_id, plan["id"], strength_from.isoformat(), reach_to,
                                       statuses=("planned", "done", "skipped"))
    change = plan_strength_change(plan, strength_days, first_day, last_day,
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
    fill_needed = bool(database.execute(
        "SELECT id FROM strength_workouts WHERE plan_id = ? AND status = 'planned' AND plan_json IS NULL LIMIT 1",
        (plan["id"],)))
    return {"planId": plan["id"], "added": change["added"], "removed": change["removed"],
            "weeksShort": change["weeks_short"], "firstDay": first_day.isoformat(), "fillNeeded": fill_needed}

