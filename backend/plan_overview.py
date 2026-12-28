"""The Plan screen's reply (GET /plan): the whole plan as Mon–Sun weeks with each day's run and status,
each week's name, and done/total counts over the whole plan. Each day's `extras` are her runs outside the plan
(ones she added, done one-offs) and `strength` her strength day (or None); the totals stay plan runs only.

Read-only, and imports only the database and planned-workout helpers so the app server's cold
start stays free of COROS and Claude.
"""

from datetime import date, datetime, timedelta

from backend.account_logins import CONNECTED_SERVICES_SQL, services_from_sql
from backend.db import Database
from backend.plan_generation_runs import COACH_JOBS, running_job_sql
from backend.planned_workouts import (
    ACTIVE_PLAN_COLUMNS,
    ACTIVE_PLAN_WHERE,
    DAY_PREFERENCE,
    DONE_STATUS,
    MISSED_STATUS,
    PLANNED_STATUS,
    RUNS_TABLE,
    SKIPPED_STATUS,
    pick_day_workout,
    plan_week,
    plan_week_number,
    planned_minutes,
    read_ad_hoc_workouts,
    read_added_walks_for_screens,
    read_current_plan,
    read_plan_workouts,
    reply_kind,
    reply_status,
    rows_by_day,
)
from backend.strength_days import can_mark_strength_done, read_strength_days, strength_reply
from backend.user_time_zone import local_today

# Older plans saved no week names: the phase stands in when one was saved.
_PHASE_LABELS = {"walk_run": "Walk-run", "build": "Build", "intervals": "Intervals", "goal": "Goal week"}
_DAY_PREFERENCE = (*DAY_PREFERENCE, "skipped")


def last_run_day_sql(plan_sql: str) -> str:
    """The plan's latest run day (ISO, NULL with none), for the plan id expression `plan_sql`."""
    return (f"(SELECT MAX(scheduled_date) FROM {RUNS_TABLE} WHERE plan_id = {plan_sql}"
            " AND status IN ('planned', 'completed', 'missed', 'skipped'))")


class PlanChangeError(ValueError):
    """An app change to her plan that can't be made; `code` is fixed text the app maps to a message."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def busy_plan_refusal(plan: dict | None) -> str | None:
    """Why an app change can't start on `read_plan_state`'s plan: `no_active_plan` (none, or paused), or the coach
    job running (`plan_building`, `check_in_running`, `pace_change_running`); None when it can."""
    if plan is None:
        return "no_active_plan"
    return coach_job_refusal(plan, COACH_JOBS)


def coach_job_refusal(jobs: dict, codes) -> str | None:
    """The first of `codes` (`COACH_JOBS`' refusal codes, in the order given) whose job `jobs` says is running."""
    return next((code for code in codes if jobs[code]), None)


def read_coach_state(database: Database, user_id: str, now: datetime) -> dict:
    """{jobs: {code: running} for each of `COACH_JOBS`, plan: her active plan (`read_active_plan`'s keys plus
    `last_run_day`) or None, today: her local date at `now` (from her saved `users.timezone`), connected_services:
    the services she has a login stored for}, in one read-only call:
    every start path's check of which coach job is running. A job past `STALE_AFTER` has stopped; it's left for
    `fail_stale_runs`."""
    job_sql = {code: running_job_sql(table, user_id, now) for code, table in COACH_JOBS.items()}
    # One row even without an active plan, so the job flags always come back.
    [row] = database.execute(
        f"SELECT {', '.join(f'{sql} AS {code}' for code, (sql, _) in job_sql.items())}, {ACTIVE_PLAN_COLUMNS},"
        f" {last_run_day_sql('plans.id')} AS last_run_day, (SELECT timezone FROM users WHERE id = ?) AS timezone,"
        f" {CONNECTED_SERVICES_SQL} AS connected_services"
        f" FROM (SELECT 1) LEFT JOIN plans ON {ACTIVE_PLAN_WHERE}",
        (*(arg for _, args in job_sql.values() for arg in args), user_id, user_id, user_id))
    jobs = {code: bool(row.pop(code)) for code in COACH_JOBS}
    today = local_today(row.pop("timezone"), now)
    connected_services = services_from_sql(row.pop("connected_services"))
    return {"jobs": jobs, "plan": row if row["id"] is not None else None, "today": today,
            "connected_services": connected_services}


def read_plan_state(database: Database, user_id: str, now: datetime) -> dict | None:
    """Her active plan (`read_active_plan`'s keys) with whether each coach job is running (`plan_building`,
    `check_in_running`, `pace_change_running`), `last_run_day`, `today` and `connected_services` (`read_coach_state`'s),
    in one read-only call, or None without one."""
    state = read_coach_state(database, user_id, now)
    return None if state["plan"] is None else dict(state["plan"], **state["jobs"], today=state["today"],
                                                   connected_services=state["connected_services"])


def _read_last_run_day(database: Database, plan_id: str) -> str | None:
    [row] = database.execute(f"SELECT {last_run_day_sql('?')} AS last_day", (plan_id,))
    return row["last_day"]


def _plan_weeks(start_date: str, weeks_total: int, last_run_day: str | None) -> int:
    start = date.fromisoformat(start_date)
    return max(weeks_total, plan_week(start, date.fromisoformat(last_run_day)) if last_run_day else 0)


def plan_week_and_count(database: Database, plan_id: str, start_date: str, weeks_total: int,
                        day: date) -> tuple[int, int]:
    """(the plan week `day` falls in, how many weeks the plan runs), the week clamped to 1..that count. The weeks
    run to her latest plan run, past `weeks_total` once a resume moved runs past the planned end (counted from
    `start_date`, week 1's Monday, even when she starts mid-week). Plan, Today and the run page all number weeks
    this way."""
    weeks = _plan_weeks(start_date, weeks_total, _read_last_run_day(database, plan_id))
    return plan_week_number(start_date, weeks, day), weeks


def last_day_of_weeks(start_date: str, weeks: int) -> date:
    """The Sunday ending a plan of `weeks` weeks from `start_date` (`plan_week_and_count`'s count)."""
    return date.fromisoformat(start_date) + timedelta(weeks=weeks, days=-1)


def plan_last_day(start_date: str, weeks_total: int, last_run_day: str | None) -> date:
    """The last day of the plan's last week, from its latest run day (`last_run_day_sql`)."""
    return last_day_of_weeks(start_date, _plan_weeks(start_date, weeks_total, last_run_day))


def last_plan_day(database: Database, plan: dict) -> date:
    """The last day of the plan's last week (`plan_week_and_count`'s, so it moves with a resume or a check-in's
    restart weeks): the Plan screen's last day (`lastPlanDay`), so the last day she can add a run."""
    return plan_last_day(plan["start_date"], plan["weeks_total"], _read_last_run_day(database, plan["id"]))


def pause_day(plan_status: str, paused_on: str | None) -> date | None:
    """The day a paused plan was paused, from which its days are on hold; None when it isn't paused."""
    return date.fromisoformat(paused_on) if plan_status == "paused" and paused_on else None


def _rows_dot(rows: list[dict], day: date, today: date) -> str | None:
    statuses = {row["status"] for row in rows}
    if DONE_STATUS in statuses:
        return "done"
    if day == today:
        return "today" if statuses - {"skipped"} else None
    if day > today and "planned" in statuses:
        return "scheduled"
    return None


def day_dot(run_rows: list[dict], strength_rows: list[dict], day: date, today: date, paused: bool) -> dict:
    """The day's `dot` on Today's week strip and what it stands for (`dotFor`: "run" or "strength", so the app can
    colour them apart): its runs (the plan's and her own) decide before its strength day; both None on a rest or
    skipped day, and on every day while paused (nothing is scheduled)."""
    if not paused:
        for dot_for, rows in (("run", run_rows), ("strength", strength_rows)):
            dot = _rows_dot(rows, day, today)
            if dot:
                return {"dot": dot, "dotFor": dot_for}
    return {"dot": None, "dotFor": None}


def week_run_counts(rows: list[dict]) -> dict:
    """A week's ring: its plan runs done and planned. Runs outside the plan stay out; two runs on one date
    count twice."""
    return {"workoutsDone": sum(row["status"] == DONE_STATUS for row in rows), "workoutsTotal": len(rows)}


def _status(row: dict, day: date, today: date, paused_on: date | None) -> str:
    """A run's or strength day's status on the Plan screen."""
    if row["status"] == DONE_STATUS:
        return reply_status(DONE_STATUS)
    if paused_on is not None and day >= paused_on:
        return "onhold"
    if row["status"] in (MISSED_STATUS, SKIPPED_STATUS):
        return reply_status(row["status"])
    return "today" if day == today else "upcoming"


def _strength_day(row: dict, day: date, today: date, paused_on: date | None, plan_status: str) -> dict:
    """A strength day's reply; `canMarkDone` on a past day she can still mark done (today's is offered on
    Today and its page, not here)."""
    status = strength_status(row, day, today, paused_on)
    return {**strength_reply(row, status),
            "canMarkDone": status == "past" and can_mark_strength_done(row, plan_status, today)}


def strength_status(row: dict, day: date, today: date, paused_on: date | None) -> str:
    """A strength day's status: a run's, except a past day still planned is `past` (shown muted). Done comes from
    the app or the GM2's session with the exact sent name, so an unmarked past day isn't `upcoming` and isn't
    called missed either."""
    status = _status(row, day, today, paused_on)
    return "past" if status == "upcoming" and day < today else status


def _day(day: date, row: dict | None, today: date, paused_on: date | None) -> dict:
    if row is None:
        return {"id": None, "date": day.isoformat(), "kind": "rest", "title": None, "minutes": None, "distanceKm": None,
                "status": "upcoming"}
    status = _status(row, day, today, paused_on)
    minutes = planned_minutes(row)
    return {
        "id": row["id"],
        "date": day.isoformat(),
        "kind": reply_kind(row),
        "title": row["title"],
        "minutes": round(minutes) if minutes is not None else None,
        "distanceKm": row["actual_distance_km"] if row["status"] == DONE_STATUS else None,
        "status": status,
    }


def _extra(row: dict, today: date) -> dict:
    """A run or added walk outside the plan (`type`): its planned minutes (a stray run has none: its actual minutes)
    and done distance."""
    done = row["status"] == DONE_STATUS
    minutes = planned_minutes(row)
    if minutes is None and done and row["actual_duration_seconds"]:
        minutes = row["actual_duration_seconds"] / 60
    return {
        "id": row["id"],
        "type": row["type"],
        "title": row["title"],
        "minutes": round(minutes) if minutes is not None else None,
        "distanceKm": row["actual_distance_km"] if done else row["planned_distance_km"],
        "status": reply_status(DONE_STATUS) if done else "today" if row["scheduled_date"] == today.isoformat() else "upcoming",
    }


def build_plan_overview(database: Database, user_id: str, today: date) -> dict:
    """The Plan reply for `today` (her local date). `{"state": "none"}` without an active or paused plan."""
    plan = read_current_plan(database, user_id)
    if not plan:
        return {"state": "none"}
    start, first = date.fromisoformat(plan["start_date"]), date.fromisoformat(plan["first_day"])
    weeks_total = plan["weeks_total"]
    paused_on = pause_day(plan["status"], plan["paused_on"])

    rows = read_plan_workouts(database, user_id, plan["id"], start.isoformat(), "9999-12-31")
    current_week, weeks_count = plan_week_and_count(database, plan["id"], plan["start_date"], weeks_total, today)
    last_day = last_day_of_weeks(plan["start_date"], weeks_count)
    week_rows = database.execute("SELECT week, title, phase, deload FROM plan_weeks WHERE plan_id = ?", (plan["id"],))
    # Weeks past the plan's end (after a resume) have no name.
    saved_weeks = {row["week"]: row for row in week_rows if row["week"] <= weeks_total}
    extras = read_ad_hoc_workouts(database, user_id, start.isoformat(), last_day.isoformat())
    # Walks she added list beside them, never in a dot, ring or total (a walk is never running).
    walks = read_added_walks_for_screens(database, user_id, start.isoformat(), last_day.isoformat())
    strength_rows = read_strength_days(database, user_id, plan["id"], start.isoformat(), last_day.isoformat(),
                                       (PLANNED_STATUS, DONE_STATUS, SKIPPED_STATUS))

    paused = plan["status"] == "paused"
    runs_by_day, extras_by_day, strength_by_day = rows_by_day(rows), rows_by_day(extras), rows_by_day(strength_rows)
    walks_by_day = rows_by_day(walks)

    weeks = []
    for number in range(1, weeks_count + 1):
        saved = saved_weeks.get(number, {})
        first_day = start + timedelta(days=7 * (number - 1))
        week_days = [first_day + timedelta(days=offset) for offset in range(7)]
        days = []
        for day in week_days:
            if day < first:  # a mid-week start: week 1 lists only her days
                continue
            strength = pick_day_workout(strength_by_day[day], _DAY_PREFERENCE)
            days.append({
                **_day(day, pick_day_workout(runs_by_day[day], _DAY_PREFERENCE), today, paused_on),
                "extras": [_extra(row, today) for row in extras_by_day[day] + walks_by_day[day]],
                "strength": strength and _strength_day(strength, day, today, paused_on, plan["status"]),
                **day_dot(runs_by_day[day] + extras_by_day[day], strength_by_day[day], day, today, paused),
            })
        weeks.append({
            "number": number,
            "title": saved.get("title") or _PHASE_LABELS.get(saved.get("phase")),
            "phase": saved.get("phase"),
            "deload": bool(saved.get("deload")),
            "days": days,
            # The week's ring on Today's strip, counted over the whole Mon–Sun week as GET /today counts it.
            **week_run_counts([row for day in week_days for row in runs_by_day[day]]),
        })

    done = [row for row in rows if row["status"] == DONE_STATUS]
    elapsed_weeks = (today - start).days // 7
    return {
        "goalType": plan["goal_type"],
        "status": plan["status"],
        "pausedOn": plan["paused_on"],
        "today": today.isoformat(),
        "targetDate": plan["target_date"],
        # A resume can move runs past the goal date, which stays put: the screen says so.
        "pastTarget": bool(plan["target_date"]) and any(
            row["scheduled_date"] > plan["target_date"] for row in rows if row["status"] != "skipped"),
        "currentWeek": current_week,
        "firstPlanDay": plan["first_day"],  # an added run can't go before it
        "lastPlanDay": last_day.isoformat(),
        "runDaysPerWeek": plan["days_per_week"],
        "strengthDaysPerWeek": plan["strength_days_per_week"],
        "strengthSessionMinutes": plan["strength_session_minutes"],
        "strengthGoal": plan["strength_goal"],  # running | tone; plans made before it: running
        "progression": plan["progression"],  # habit | balanced | goal_date; plans made before it: balanced
        "maxRunMin": plan["max_run_min"],  # null: no cap
        "totals": {
            "weeksDone": min(max(elapsed_weeks, 0), weeks_count),  # weeks whose Sunday is before today
            "weeksTotal": weeks_total,
            "sessionsDone": len(done),
            "sessionsTotal": len(rows),
            "minutesDone": round(sum(row["actual_duration_seconds"] or 0 for row in done) / 60),
            "minutesPlanned": round(sum(planned_minutes(row) or 0 for row in rows)),
        },
        "weeks": weeks,
    }
