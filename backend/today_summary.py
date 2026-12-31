"""The Today screen's reply: today's run with its WHY TODAY, today's strength day with its exercises, this week's
strip and totals, today's result once it's done (with the coach's post-run line), where she left off while paused,
whether a missed-runs check-in is due, whether to offer to ease the plan, or 'empty'.

Read-only, and imports only the database, planned-workout, plan-week, strength-day, feedback, ease-offer and
post-run-line helpers so the app server's cold start stays free of COROS and Claude.
"""

from datetime import date, datetime, timedelta

from backend.check_in import check_in_state
from backend.db import Database
from backend.ease_explanations import eased_why
from backend.ease_offer import ease_offer_due
from backend.planned_workouts import (
    DONE_STATUS,
    EASY_SESSION_TYPES,
    MISSED_STATUS,
    PLANNED_STATUS,
    SKIPPED_STATUS,
    display_blocks,
    parse_steps,
    pick_day_workout,
    planned_minutes,
    read_outside_plan,
    read_current_plan,
    read_plan_workouts,
    reply_status,
    rows_by_day,
)
from backend.plan_overview import day_dot, last_day_of_weeks, plan_week_and_count, week_run_counts
from backend.post_run_message import post_run_message
from backend.strength_days import read_strength_days, strength_reply
from backend.workout_feedback import next_planned_workout, rating_reply


def _minutes(value: float | None) -> int | None:
    return round(value) if value is not None else None


def _workout(rows: list[dict], ad_hoc_rows: list[dict], steps: dict) -> dict | None:
    """Today's run: the plan's done or planned one, then a done run outside the plan (`adHoc`: a run she ran
    without starting the plan's watch entry beats that entry saved missed), then the plan's missed one, then
    a run or walk she added still planned; None on a rest day. `steps`: each row's `parse_steps` result by id. Its watch
    steps (`blocks`) only while it's still to run: the app shows them on a planned run only."""
    for day_rows, statuses, ad_hoc in ((rows, (DONE_STATUS, PLANNED_STATUS), False),
                                       (ad_hoc_rows, (DONE_STATUS,), True), (rows, (MISSED_STATUS,), False),
                                       (ad_hoc_rows, (PLANNED_STATUS,), True)):
        row = pick_day_workout(day_rows, statuses)
        if row is not None:
            break
    else:
        return None
    workout = {
        "id": row["id"],
        "type": row["type"],
        "title": row["title"],
        "sessionType": row["session_type"],
        "date": row["scheduled_date"],
        "minutes": _minutes(planned_minutes(row, steps[row["id"]])),
        "distanceKm": row["planned_distance_km"],
        "why": _why(row),
        "status": reply_status(row["status"]),
        "blocks": display_blocks(steps[row["id"]]) if row["status"] == PLANNED_STATUS else [],
        "easySession": row["session_type"] in EASY_SESSION_TYPES,
    }
    return {**workout, "adHoc": True} if ad_hoc else workout


def _why(row: dict) -> str | None:
    """Its WHY TODAY: why the nightly check eased it (`eased_why`), else its saved line, else its adjustment's reason."""
    return eased_why(row) or row["why_today"] or row["adjustment_reason"]


def _result(row: dict) -> dict:
    """What COROS recorded for a done run; no pace without a distance (e.g. an indoor run)."""
    distance_km, duration_s = row["actual_distance_km"], row["actual_duration_seconds"]
    result = {"distanceKm": distance_km, "durationS": duration_s}
    if distance_km and duration_s:
        result["avgPaceSPerKm"] = round(duration_s / distance_km)
    return result


def _streak(rows: list[dict], today: date) -> int:
    """Runs done in a row before today, newest first; a missed or skipped run ends it. Runs still
    planned (e.g. while paused) neither count nor end it."""
    streak = 0
    for row in reversed([row for row in rows if row["scheduled_date"] < today.isoformat()]):
        if row["status"] in (MISSED_STATUS, SKIPPED_STATUS):
            break
        if row["status"] == DONE_STATUS:
            streak += 1
    return streak


def _paused(database: Database, user_id: str, plan: dict, today: date) -> dict:
    """Where she left off: the week she paused in, and done/total runs over the whole plan (done counted
    as the pause command counts it)."""
    rows = read_plan_workouts(database, user_id, plan["id"], "0001-01-01", "9999-12-31")  # every date
    paused_on = date.fromisoformat(plan["paused_on"]) if plan["paused_on"] else today
    week, weeks = plan_week_and_count(database, plan["id"], plan["start_date"], plan["weeks_total"], paused_on)
    return {
        "pausedOn": plan["paused_on"],
        "week": week,
        "weeksTotal": weeks,
        "planWorkoutsDone": sum(row["status"] == DONE_STATUS for row in rows),
        "planWorkoutsTotal": len(rows),
        "streak": _streak(rows, today),
    }


def build_today(database: Database, user_id: str, today: date, now: datetime, units: str = "km") -> dict:
    """The Today reply for `today` (her local date) at `now`, its text in `units` ('km' or 'mi').
    `{"state": "empty"}` without an active or paused plan."""
    plan = read_current_plan(database, user_id)
    if not plan:
        return {"state": "empty"}
    paused = plan["status"] == "paused"

    # The Monday-to-Sunday week holding today: plan weeks run from week 1's Monday, so it's the plan week while the plan runs.
    first_day = today - timedelta(days=today.weekday())
    days = [first_day + timedelta(days=offset) for offset in range(7)]
    rows = read_plan_workouts(database, user_id, plan["id"], days[0].isoformat(), days[-1].isoformat())
    by_day = rows_by_day(rows)
    # Runs outside the plan (added ones, done one-offs) show on their day; the week totals stay plan-only.
    ad_hoc_rows, week_walks = read_outside_plan(database, user_id, days[0].isoformat(), days[-1].isoformat())
    ad_hoc_by_day = rows_by_day(ad_hoc_rows)
    # Today's added walk still to do: Today's card only, never the strip or the totals (a walk is never running).
    walk_rows = [] if paused else [row for row in week_walks if row["scheduled_date"] == today.isoformat()
                                   and row["status"] == PLANNED_STATUS]

    # Each row's saved steps, read once for its minutes and today's watch steps.
    steps = {row["id"]: parse_steps(row["steps_json"]) for row in rows + ad_hoc_rows + walk_rows}

    done = [row for row in rows if row["status"] == DONE_STATUS]
    workout = None if paused else _workout(by_day[today], ad_hoc_by_day[today] + walk_rows, steps)
    completed = workout is not None and workout["status"] == reply_status(DONE_STATUS)
    # The week's strength days still to do, or done; none while paused or once skipped. At most one a day: the
    # one_live_workout_per_day index (one live plan session per type a day).
    strength_rows = [] if paused else read_strength_days(
        database, user_id, plan["id"], days[0].isoformat(), days[-1].isoformat())
    strength_by_day = rows_by_day(strength_rows)
    strength = strength_by_day[today]
    week, weeks = plan_week_and_count(database, plan["id"], plan["start_date"], plan["weeks_total"], today)
    reply = {
        "state": "paused" if paused else "completed" if completed else "planned",
        "week": {
            "number": week,
            "total": weeks,
            **week_run_counts(rows),
            "minutesDone": _minutes(sum((row["actual_duration_seconds"] or 0) for row in done) / 60),
            "minutesPlanned": _minutes(sum(planned_minutes(row, steps[row["id"]]) or 0 for row in rows)),
        },
        "strip": [
            {"date": day.isoformat(), "isToday": day == today,
             **day_dot(by_day[day] + ad_hoc_by_day[day], strength_by_day[day], day, today, paused)}
            for day in days
        ],
        "workout": workout,
        "targetDate": plan["target_date"],  # the goal date, None for a plan without one
        "strength": strength_reply(strength[0], reply_status(DONE_STATUS) if strength[0]["status"] == DONE_STATUS else "today")
                    if strength else None,
    }
    if completed:
        today_rows = by_day[today] + ad_hoc_by_day[today]
        row = next(row for row in today_rows if row["id"] == workout["id"])
        reply["result"] = _result(row)
        # The rating only: the note may hold health details.
        reply["result"].update(rating_reply(row["effort_rating"]))  # once rated, the app stops asking how it felt
        if not workout.get("adHoc"):  # an added run has no plan minutes to compare: the app's neutral line covers it
            reply["result"]["coachMessage"] = post_run_message(
                row, row["effort_rating"], next_planned_workout(database, user_id, today), units, today)
    if paused:
        reply["paused"] = _paused(database, user_id, plan, today)
    else:
        reply["checkIn"] = check_in_state(database, user_id, today, now)  # {due, missedInARow}: the bell's badge
        last_day = last_day_of_weeks(plan["start_date"], weeks)
        reply["easeOffer"] = ease_offer_due(database, user_id, plan, today, last_day)  # the "ease the plan?" card
    return reply
