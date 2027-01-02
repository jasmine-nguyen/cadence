"""The app's server addresses: one function per address, listed in `ROUTES`. No AWS knowledge.

`handle_request` checks the login, then calls the route. The user always comes from the
login's `sub`, never from the request. Any login with a verified email is served (sign-up is open);
its first `/me` creates its own row. An unverified one is refused and never creates a row.

To add an address: write `def get_thing(database, request) -> Response`, add one line to
`ROUTES` (e.g. `"GET /workouts/{id}": get_workout`; `{id}` lands in `request.path_params`),
and test it in `tests/test_app_api.py`. The API Gateway route is `$default`, so no
Terraform change is needed.
"""

import json
import re
import sqlite3
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from backend import account_logins, coach_limits
from backend import (activity_history, check_in, ease_offer, hold_week, menstrual_cycle, pace_change, plan_generation_runs,
                     running_shoes, strength_schedule, weather_forecast, workout_feedback, workout_reschedule)
from backend.ad_hoc_runs import add_ad_hoc_run
from backend.db import Database, TursoSqlError
from backend.distance_units import read_units
from backend.insights_summary import build_insights
from backend.iso_dates import parse_iso_date
from backend.plan_overview import build_plan_overview, read_coach_state
from backend.plan_pause import PlanPauseError, earliest_change_day, nightly_check_done, pause_plan, resume_plan
from backend.plan_validation import PROGRESSIONS, valid_run_cap
from backend.strength_progress import read_exercise_history
from backend.today_summary import build_today
from backend.user_time_zone import local_today
from backend.workout_detail import build_strength_detail, build_workout, mark_workout_done, skip_workout
from backend.workout_steps import valid_heart_rate_pair

def _no_plan_generation_starter(run_id: str) -> None:
    raise RuntimeError("no plan generation starter")


def _no_check_in_starter(check_in_id: str) -> None:
    raise RuntimeError("no check-in starter")


def _no_strength_fill_starter(plan_id: str) -> None:
    raise RuntimeError("no strength fill starter")


def _no_pace_change_starter(pace_change_id: str) -> None:
    raise RuntimeError("no pace change starter")


def _no_login_checker(service: str, login: dict) -> None:
    raise RuntimeError("no login checker")


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    user_id: str  # the login's `sub`
    email: str
    body: Any
    path_params: dict[str, str]
    # Starts the background plan build for a run id (the Lambda's async invoke); passed in so this file has no AWS.
    start_plan_generation: Callable[[str], None]
    # Starts the background check-in re-plan for a check-in id, likewise.
    start_check_in: Callable[[str], None] = _no_check_in_starter
    # Tries a login live (service, {email, password, region}); raises an error whose `kind` is refused, timeout or
    # unavailable. Passed in so this file never signs in to COROS or Speediance itself.
    check_login: Callable[[str, dict], None] = _no_login_checker
    creds_key: str = ""  # the secret's CADENCE_CREDS_KEY, which encrypts saved logins
    # Starts the background job that writes a plan's missing strength exercises, for a plan id, likewise.
    start_strength_fill: Callable[[str], None] = _no_strength_fill_starter
    # Starts the background pace change re-plan for a pace change id, likewise.
    start_pace_change: Callable[[str], None] = _no_pace_change_starter
    # On the secret's CADENCE_INVITED_EMAILS: her coach jobs are never counted or refused (`coach_limits`).
    limits_exempt: bool = False


@dataclass(frozen=True)
class Response:
    status: int
    body: Any = None


def get_me(database: Database, request: Request) -> Response:
    """The login's profile, created on its first call."""
    clash = database.execute(
        "SELECT id FROM users WHERE lower(email) = lower(?) AND id != ?", (request.email, request.user_id)
    )
    if clash:
        return Response(409, {"error": "profile conflict"})
    database.execute(
        "INSERT INTO users (id, email, created_at) VALUES (?, ?, ?) ON CONFLICT(id) DO NOTHING",
        (request.user_id, request.email, datetime.now(timezone.utc).isoformat()),
    )
    return Response(200, _profile(database, request.user_id))


def _watch_sync_columns(user_id: str) -> tuple[str, tuple]:
    """The users-row columns (with their args) `_watch_sync` reads: her last watch sync and whether a new plan's
    sync is still to come."""
    pending_sql, pending_args = plan_generation_runs.watch_sync_pending_sql(user_id, datetime.now(timezone.utc))
    return f"coros_synced_at, {pending_sql} AS watch_sync_pending", pending_args


def _watch_sync(row: dict) -> dict[str, Any]:
    """`/me`'s and Today's watch-sync fields from `_watch_sync_columns`."""
    return {"corosSyncedAt": row["coros_synced_at"], "watchSyncPending": bool(row["watch_sync_pending"])}


def _profile(database: Database, user_id: str) -> dict[str, Any]:
    """The `/me` reply for an existing row."""
    sync_sql, sync_args = _watch_sync_columns(user_id)
    row = database.execute(
        "SELECT id, email, timezone, units, reminder_on, reminder_time, shoe_threshold_km, age, weight_kg, height_cm, sex,"
        f" running_background, runs_per_week_now, injuries_json, lthr_bpm, max_hr_bpm, {sync_sql} FROM users WHERE id = ?",
        (*sync_args, user_id),
    )[0]
    return {
        "id": row["id"],
        "email": row["email"],
        "timezone": row["timezone"],
        "units": row["units"],
        "dailyReminder": bool(row["reminder_on"]),
        "reminderTime": row["reminder_time"],  # kept while the reminder is off
        "shoeThresholdKm": row["shoe_threshold_km"],
        "age": row["age"],
        "weightKg": row["weight_kg"],
        "heightCm": row["height_cm"],
        "sex": row["sex"],
        "runningBackground": row["running_background"],
        "runsPerWeekNow": row["runs_per_week_now"],
        "injuries": json.loads(row["injuries_json"]) if row["injuries_json"] else None,
        **_watch_sync(row),
        "lthrBpm": row["lthr_bpm"],
        "maxHrBpm": row["max_hr_bpm"],
    }


# The only settings `PATCH /me` may change: reply key → column. Column names come from here, never the request.
_SETTINGS_COLUMNS = {"units": "units", "reminderTime": "reminder_time", "shoeThresholdKm": "shoe_threshold_km",
                     "lthrBpm": "lthr_bpm", "maxHrBpm": "max_hr_bpm"}
# Heart rate is saved only as a pair (checked together: the database wants max above threshold), in `PATCH /me` and
# the plan build's profile alike.
_HEART_RATE_KEYS = ("lthrBpm", "maxHrBpm")
_REMINDER_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")  # ASCII digits only: \d takes any script's


def _valid_heart_rate(change: dict) -> bool:
    """No heart-rate key, or both as a valid pair (`valid_heart_rate_pair`)."""
    present = [key in change for key in _HEART_RATE_KEYS]
    if not any(present):
        return True
    return all(present) and valid_heart_rate_pair(*(change[key] for key in _HEART_RATE_KEYS))


def _valid_setting(key: str, value: Any) -> bool:
    if key in _HEART_RATE_KEYS:  # checked as a pair by `_valid_heart_rate`
        return True
    if key == "units":
        return value in ("km", "mi")
    if key == "reminderTime":  # None turns the reminder off
        return value is None or (isinstance(value, str) and _REMINDER_TIME.fullmatch(value) is not None)
    # shoeThresholdKm: the Settings slider's range and step.
    return type(value) is int and 300 <= value <= 800 and value % 10 == 0


def update_me(database: Database, request: Request) -> Response:
    """Save the given settings (units, reminder time, shoe threshold, heart rate) and reply with the profile.

    Heart rate comes as a pair, `lthrBpm` and `maxHrBpm`: two whole bpm, or both null to go back to effort targets.
    """
    change = request.body
    if (
        not isinstance(change, dict)
        or not change
        or any(key not in _SETTINGS_COLUMNS or not _valid_setting(key, value) for key, value in change.items())
        or not _valid_heart_rate(change)
    ):
        return Response(400, {"error": "bad settings"})  # fixed text: never echo the input
    if not database.execute("SELECT id FROM users WHERE id = ?", (request.user_id,)):
        return Response(404, {"error": "no profile"})
    # A reminder time turns the reminder on; null turns it off and keeps the time for switching back on.
    if "reminderTime" in change and change["reminderTime"] is None:
        del change["reminderTime"]
        assignments = ["reminder_on = 0"]
    else:
        assignments = ["reminder_on = 1"] if "reminderTime" in change else []
    assignments += [f"{_SETTINGS_COLUMNS[key]} = ?" for key in change]
    database.execute(f"UPDATE users SET {', '.join(assignments)} WHERE id = ?", (*change.values(), request.user_id))
    return Response(200, _profile(database, request.user_id))


_PUSH_TOKEN = re.compile(r"ExponentPushToken\[[A-Za-z0-9_-]+\]")


def _push_token_body(body: Any, allow_null: bool) -> tuple[bool, str | None]:
    """(valid, token) for a `{"token": ...}` body: an Expo token, or null only when `allow_null`."""
    if not isinstance(body, dict) or "token" not in body:
        return False, None
    token = body["token"]
    if token is None:
        return allow_null, None
    return isinstance(token, str) and _PUSH_TOKEN.fullmatch(token) is not None, token


def put_push_token(database: Database, request: Request) -> Response:
    """Register this phone for her daily reminder (`{"token": "ExponentPushToken[...]"}`; each phone has its own),
    or forget all her phones (`{"token": null}`, older apps' sign-out). Replies 204: the token is never echoed."""
    valid, token = _push_token_body(request.body, allow_null=True)
    if not valid:
        return Response(400, {"error": "bad push token"})  # fixed text: never echo the input
    if token is None:
        database.execute("DELETE FROM push_tokens WHERE user_id = ?", (request.user_id,))
    else:
        # The token is the key, so a phone left on another login (sign-out's forget is best-effort) moves to this
        # one: one phone never gets two people's reminders. No row yet saves nothing, as before.
        database.execute(
            "INSERT INTO push_tokens (token, user_id, created_at) SELECT ?, id, ? FROM users WHERE id = ?"
            " ON CONFLICT (token) DO UPDATE SET user_id = excluded.user_id, created_at = excluded.created_at",
            (token, datetime.now(timezone.utc).isoformat(), request.user_id),
        )
    return Response(204)


def forget_push_token(database: Database, request: Request) -> Response:
    """Stop reminders to this phone only (`{"token": "ExponentPushToken[...]"}`, on sign-out). 204 whether or not
    it was hers: another person's token is left alone, and the reply never says whose it is."""
    valid, token = _push_token_body(request.body, allow_null=False)
    if not valid:
        return Response(400, {"error": "bad push token"})
    database.execute("DELETE FROM push_tokens WHERE token = ? AND user_id = ?", (token, request.user_id))
    return Response(204)


def get_activities(database: Database, request: Request) -> Response:
    """The Activities list: totals and done runs by month, newest first."""
    units = read_units(database, request.user_id)
    return Response(200, activity_history.list_activities(database, request.user_id, units))


def get_activity(database: Database, request: Request) -> Response:
    """One done run's page. Another user's, a not-done or an unknown id is 404."""
    activity = activity_history.get_activity(
        database, request.user_id, request.path_params["id"], read_units(database, request.user_id)
    )
    return Response(200, activity) if activity else Response(404, {"error": "not found"})


def get_strength_exercise(database: Database, request: Request) -> Response:
    """One exercise's history for its page, from her own saved GM2 sets only. An id that isn't a positive whole
    number, or an exercise she has never done (another person's included), is 404, never echoed."""
    raw = request.path_params["id"]
    exercise_id = int(raw) if raw.isascii() and raw.isdigit() else 0
    in_range = 0 < exercise_id < 2**63  # past SQLite's integer limit the database refuses it: never saved, so not found
    history = read_exercise_history(database, request.user_id, exercise_id) if in_range else None
    return Response(200, history) if history else Response(404, {"error": "not found"})


def _user_today(database: Database, user_id: str) -> date:
    """Today in her time zone (Melbourne when unset or unknown)."""
    rows = database.execute("SELECT timezone FROM users WHERE id = ?", (user_id,))
    return local_today(rows[0]["timezone"] if rows else None, datetime.now(timezone.utc))


def get_today(database: Database, request: Request) -> Response:
    """The Today screen, for today in her time zone, with her last watch sync (and whether a new plan's is still to
    come) when she has a plan. Writes nothing."""
    user_id = request.user_id
    today = build_today(database, user_id, _user_today(database, user_id), datetime.now(timezone.utc),
                        units=read_units(database, user_id))
    if today["state"] != "empty":
        # A plan's user row always exists (plans.user_id is a foreign key).
        sync_sql, sync_args = _watch_sync_columns(user_id)
        row = database.execute(f"SELECT {sync_sql} FROM users WHERE id = ?", (*sync_args, user_id))[0]
        today.update(_watch_sync(row))
    return Response(200, today)


def get_insights(database: Database, request: Request) -> Response:
    """The Insights screen, for this week in her time zone. Writes nothing."""
    return Response(200, build_insights(database, request.user_id, _user_today(database, request.user_id)))


def get_workout(database: Database, request: Request) -> Response:
    """Workout Detail for one of her plan's runs or strength days. A replaced, unplanned, unknown or other user's one
    is 404."""
    user_id, workout_id, today = request.user_id, request.path_params["id"], _user_today(database, request.user_id)
    workout = (build_workout(database, user_id, workout_id, today, datetime.now(timezone.utc))
               or build_strength_detail(database, user_id, workout_id, today))
    return Response(200, workout) if workout else Response(404, {"error": "not found"})


DEFAULT_RUN_TIME = "18:00"  # matches the app's default reminder time (src/state/settings.ts)


def get_weather(database: Database, request: Request) -> Response:
    """The forecast at her planned run time (her reminder time, else 6pm) for a day in the forecast window."""
    day = parse_iso_date(request.path_params["date"])
    if day is None:
        return Response(400, {"error": "bad date"})
    user_id = request.user_id
    today = _user_today(database, user_id)
    if not today <= day < today + timedelta(days=weather_forecast.FORECAST_DAYS):
        return Response(404, {"error": "no forecast"})
    rows = database.execute("SELECT reminder_time FROM users WHERE id = ?", (user_id,))
    if not rows:
        return Response(404, {"error": "no forecast"})
    forecast = weather_forecast.read_forecast(day, rows[0]["reminder_time"] or DEFAULT_RUN_TIME)
    return Response(200, forecast) if forecast else Response(503, {"error": "weather unavailable"})


def post_workout_skip(database: Database, request: Request) -> Response:
    """Skip one of her planned runs with a reason (`{"reason": ...}`) and return its refreshed detail."""
    if not isinstance(request.body, dict):
        return Response(400, {"error": "expected a JSON object"})
    user_id = request.user_id
    status, body = skip_workout(database, user_id, request.path_params["id"], request.body.get("reason"),
                                _user_today(database, user_id), datetime.now(timezone.utc))
    return Response(status, body)


def post_workout_done(database: Database, request: Request) -> Response:
    """Mark her strength day done (today or the past week) and return it refreshed."""
    user_id = request.user_id
    status, body = mark_workout_done(database, user_id, request.path_params["id"], _user_today(database, user_id))
    return Response(status, body)


def post_workout(database: Database, request: Request) -> Response:
    """Add her own easy run (`{"id": uuid, "date": ISO, "minutes": n}`), or a walk with `"type": "walk"`, from the
    watch's first day to a week ahead, within the plan's weeks (`firstPlanDay` to `lastPlanDay`)."""
    user_id = request.user_id
    status, body = add_ad_hoc_run(
        database, user_id, request.body, _user_today(database, user_id), datetime.now(timezone.utc))
    return Response(status, body)


def get_plan(database: Database, request: Request) -> Response:
    """The Plan screen: the whole plan by week, for today in her time zone, plus `earliestChangeDate` when there's
    a plan (the first day a run she moves or adds can still reach the watch; `lastPlanDay` is the last day she can
    add a run). Writes nothing."""
    today = _user_today(database, request.user_id)
    plan = build_plan_overview(database, request.user_id, today)
    if plan.get("state") == "none":
        return Response(200, plan)
    earliest = earliest_change_day(datetime.now(timezone.utc), today)
    return Response(200, {**plan, "earliestChangeDate": earliest.isoformat()})


_PAUSE_DAYS = {"1week": 7, "2weeks": 14, "until-resume": None}  # the pause sheet's choices → days until back


def post_plan_pause(database: Database, request: Request) -> Response:
    """Pause the active plan from today (`{"duration": ...}`) and reply with the pause day (`pausedOn`).

    1 and 2 weeks save the last day off, so the nightly check resumes the plan by itself.
    """
    body = request.body
    if not isinstance(body, dict) or not isinstance(body.get("duration"), str) or body["duration"] not in _PAUSE_DAYS:
        return Response(400, {"error": "bad pause"})  # fixed text: never echo the input
    user_id = request.user_id
    today = _user_today(database, user_id)
    days = _PAUSE_DAYS[body["duration"]]
    try:
        summary = pause_plan(database, user_id, today, today + timedelta(days=days) if days else None)
    except PlanPauseError:
        return Response(409, {"error": "can't pause"})
    return Response(200, {"status": "paused", "pausedOn": summary.paused_on})


def post_plan_resume(database: Database, request: Request) -> Response:
    """Resume the paused plan from tomorrow (the day after from 22:00 Melbourne).

    Replies with `resumedFrom` (the first day back), `today` and `firstPlanDay` (the plan's first day), plus
    `legDays` ({madeUpperCore, removed, alreadySent}: ISO dates) when a moved run changed a leg day; the app reloads
    the plan itself.
    """
    user_id = request.user_id
    today = _user_today(database, user_id)
    first_day = earliest_change_day(datetime.now(timezone.utc), today)
    try:
        summary = resume_plan(database, user_id, today, first_day)
    except PlanPauseError:
        return Response(409, {"error": "can't resume"})
    reply = {"status": "active", "resumedFrom": summary.first_day, "today": today.isoformat(),
             "firstPlanDay": summary.plan_start}
    leg_days = {"madeUpperCore": list(summary.legs_to_upper_core), "removed": list(summary.legs_removed),
                "alreadySent": list(summary.legs_sent_kept)}
    if any(leg_days.values()):  # only when a moved run changed one, so the app's message can name them
        reply["legDays"] = leg_days
    return Response(200, reply)


def _start_worker(database: Database, start: Callable[[str], None], table: str, job_id: str,
                  error: str) -> Response | None:
    """Start the background Lambda for a coach job just saved in `table`. When it can't start, the job is marked
    failed, its place under the usage limits goes back (the coach was never asked) and the 503 `error` comes back."""
    try:
        start(job_id)
    except Exception:
        plan_generation_runs.finish_job(database, table, job_id, "failed", datetime.now(timezone.utc))
        coach_limits.release_claim(database, job_id)
        return Response(503, {"error": error})
    return None


def post_plan_strength_days(database: Database, request: Request) -> Response:
    """Set her active plan's strength days a week and, optionally, its session length and goal (`{"strengthDays": n,
    "sessionMinutes"?: 20|30|45, "strengthGoal"?: "running"|"tone"}`), and reply with the saved
    `strengthDaysPerWeek`, `strengthSessionMinutes` and `strengthChange` {added, removed, weeksShort, firstDay,
    lengthChanged, exercisesPending}.

    New days copy the plan's workout of their kind at its length and goal; a kind the plan has none for, and upcoming
    unsent days written for another length or goal, get their exercises from the plan-build Lambda (`exercisesPending`;
    until then a day keeps its old workout); if it can't start, `--strength-only` writes them. Refused with 409 and a `code`
    (nothing saved; `gym_not_connected`: strength days without a Speediance login); errors never echo the input.
    """
    body = request.body
    count = body.get("strengthDays") if isinstance(body, dict) else None
    if not isinstance(count, int) or isinstance(count, bool):
        return Response(400, {"error": "bad strength days"})
    user_id, now = request.user_id, datetime.now(timezone.utc)
    try:
        change = strength_schedule.change_strength_days(database, user_id, count, now,
                                                        session_minutes=body.get("sessionMinutes"),
                                                        strength_goal=body.get("strengthGoal"),
                                                        limits_exempt=request.limits_exempt)
    except strength_schedule.StrengthDaysError as error:
        if error.code in ("bad_count", "bad_minutes", "bad_goal"):
            return Response(400, {"error": "bad strength days"})
        return Response(409, {"error": "can't change strength days", "code": error.code})
    plan_id, claim_id = change.pop("planId"), change.pop("claimId")
    pending = change.pop("fillNeeded") and _start_strength_fill_or_release(database, request, plan_id, claim_id)
    minutes = change.pop("sessionMinutes")
    return Response(200, {"strengthDaysPerWeek": count, "strengthSessionMinutes": minutes,
                          "strengthChange": {**change, "exercisesPending": pending}})


def _start_strength_fill_or_release(database: Database, request: Request, plan_id: str, claim_id: str) -> bool:
    """Start the plan-build Lambda's strength fill for a change that needs it; whether it started. One that can't
    start gives her claimed place back (`--strength-only` fills the days)."""
    try:
        request.start_strength_fill(plan_id)
    except Exception as error:  # the type only: AWS text may hold the payload
        print(f"strength fill: couldn't start ({type(error).__name__}); --strength-only fills the days",
              file=sys.stderr)
        coach_limits.release_claim(database, claim_id)  # the coach was never asked: her place goes back
        return False
    return True


def post_plan_strength_goal(database: Database, request: Request) -> Response:
    """Set her active plan's strength goal (`{"strengthGoal": "running"|"tone", "addLegDays"?: bool}`): her strength
    days' dates and session length never change. `addLegDays` (`tone` only; older apps leave it out) also turns one
    upper/core day a week into a light leg day where her runs leave room. Replies {strengthGoal, changed, firstDay,
    legDays ({added, weeks}, or null when not asked), exercisesPending, exercisesNotStarted}: upcoming
    unsent days copy a workout the plan has for the goal, else the plan-build Lambda rewrites them
    (`exercisesPending`; until then a day keeps its old workout, but a new leg day has no exercises);
    `exercisesNotStarted` when that job couldn't start (the same call with `addLegDays`, or `--strength-only`, tries
    again). Refused with 409 and a `code` (nothing saved); errors
    never echo the input."""
    body = request.body if isinstance(request.body, dict) else {}
    add_leg_days = body.get("addLegDays", False)
    if not isinstance(add_leg_days, bool):
        return Response(400, {"error": "bad strength goal"})
    try:
        change = strength_schedule.change_strength_goal(
            database, request.user_id, body.get("strengthGoal"), datetime.now(timezone.utc),
            limits_exempt=request.limits_exempt, add_leg_days=add_leg_days)
    except strength_schedule.StrengthDaysError as error:
        if error.code == "bad_goal":
            return Response(400, {"error": "bad strength goal"})
        return Response(409, {"error": "can't change strength goal", "code": error.code})
    needed = change["fillNeeded"]
    pending = needed and _start_strength_fill_or_release(database, request, change["planId"], change["claimId"])
    return Response(200, {"strengthGoal": change["strengthGoal"], "changed": change["changed"],
                          "firstDay": change["firstDay"], "legDays": change["legDays"], "exercisesPending": pending,
                          "exercisesNotStarted": needed and not pending})


def _watch_update(now: datetime) -> str:
    """When the watch catches up with a change made at `now`: "tonight", or "tomorrow_night" from 22:00 Melbourne."""
    return "tomorrow_night" if nightly_check_done(now) else "tonight"


def post_plan_hold_week(database: Database, request: Request) -> Response:
    """Hold her active plan's next week at this week's level (no body). Replies with
    `holdWeek` {weekStart, shortened, alreadyHeld} and `watchUpdate` ("tonight", or "tomorrow_night" from 22:00
    Melbourne). Refused with 409 and a `code` (nothing saved).
    """
    user_id, now = request.user_id, datetime.now(timezone.utc)
    try:
        held = hold_week.hold_next_week(database, user_id, now)
    except hold_week.HoldWeekError as error:
        return Response(409, {"error": "can't hold next week", "code": error.code})
    ease_offer.quiet_after_easing(database, user_id, now)
    return Response(200, {"holdWeek": held, "watchUpdate": _watch_update(now)})


def post_workout_feedback(database: Database, request: Request) -> Response:
    """Save how her done run felt on the watch's five-step scale: {"effortRating": "very_light"|"light"|"moderate"|
    "hard"|"max_effort", "note"?: text, "hurts"?: bool}. Older apps send {"felt": "easy"|"just_right"|"hard"} instead
    (Light, Moderate, Hard; a saved rating with that nearest old one, e.g. Max Effort for "hard", is kept). Saving
    again overwrites; without `hurts` (older apps) what she said before stays. The nightly check eases the days after
    a `hurts`.

    The reply carries the saved `effortRating`, its nearest old rating (`felt`, for older apps) and her next planned
    run (`nextUp`, null when none). Errors never echo the body.
    """
    body = request.body
    rating = workout_feedback.rating_from_request(body) if isinstance(body, dict) else None
    if rating is None:
        return Response(400, {"error": "bad request body"})
    effort_rating, from_old_app = rating
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        return Response(400, {"error": "bad request body"})
    note = (note or "").strip() or None
    if note and len(note) > workout_feedback.NOTE_MAX_CHARS:
        return Response(400, {"error": "bad request body"})
    hurts = body.get("hurts")
    if hurts is not None and not isinstance(hurts, bool):
        return Response(400, {"error": "bad request body"})
    result, saved_rating = workout_feedback.save_feedback(
        database, request.user_id, request.path_params["id"], effort_rating, note, datetime.now(timezone.utc), hurts,
        from_old_app=from_old_app)
    if result == "not_found":
        return Response(404, {"error": "not found"})
    if result == "not_done":
        return Response(409, {"error": "workout not done"})
    next_up = workout_feedback.next_planned_workout(
        database, request.user_id, _user_today(database, request.user_id))
    return Response(200, {**workout_feedback.rating_reply(saved_rating), "note": note, "nextUp": next_up})


def post_workout_reschedule(database: Database, request: Request) -> Response:
    """Move her planned run to another day of its week (`{"date": "YYYY-MM-DD"}`), swapping with a planned run
    already there. The app reloads the plan itself.

    `watchUpdate` says when the watch catches up ("tonight", or "tomorrow_night" from 22:00 Melbourne);
    `stillOnWatch` is the day the watch still shows a moved run on, or null.
    """
    body = request.body
    if not isinstance(body, dict) or not isinstance(body.get("date"), str):
        return Response(400, {"error": "bad date"})  # fixed text: never echo the input
    user_id = request.user_id
    today = _user_today(database, user_id)
    now = datetime.now(timezone.utc)
    status, result = workout_reschedule.reschedule_workout(
        database, user_id, request.path_params["id"], body["date"], today, now)
    if status != 200:
        return Response(status, result)
    return Response(200, {**result, "watchUpdate": _watch_update(now)})


_SEXES = ("female", "male", "na")


def _valid_profile(profile: dict) -> bool:
    """Onboarding step 1: every field optional (null or left out). Age is checked with the goal.

    Weight and height: any number over 0 up to 1000, like the app's step 1 (no tighter range there).
    """
    sex = profile.get("sex")
    for key in ("weightKg", "heightCm"):
        value = profile.get(key)
        if value is not None and not (type(value) in (int, float) and 0 < value <= 1000):  # also NaN and Infinity
            return False
    return (sex is None or sex in _SEXES) and _valid_heart_rate(profile)


def post_plan_generate(database: Database, request: Request) -> Response:
    """Start a new plan from her onboarding answers: save them on her profile and start the background build.

    Body: {profile: {age, weightKg, heightCm, sex, lthrBpm, maxHrBpm}, background: {ability, runsPerWeekNow, injuries},
    goal: {type, runDays, strengthDays, progression, maxRunMin, targetDate}} (progression habit | balanced |
    goal_date, else balanced; maxRunMin a whole 20-180, or null/left out for no cap; targetDate YYYY-MM-DD from the
    plan's start up to 26 weeks on, or null/left out for the goal's default length). Heart rate is a pair as in
    `PATCH /me`; left out, her saved values stay. Replies 202 {id, status, step}; follow it with `GET /plan/generate`.
    Refused (nothing started) with 409 until COROS is connected (`accounts not connected`), when strength days are
    asked for without a Speediance login (`gym not connected`: a runs-only plan needs none), when a plan exists
    (`plan exists`) unless `goal.replacePlan` is exactly true, or a build is already running. With `replacePlan`, the
    current (active or paused) plan runs on until the new one is saved, then is retired or removed in that same save
    (`plan_cleanup.retire_or_remove_statements`); if it changed meanwhile the build fails and nothing is saved.
    Past a usage limit (checked last): 409 `limit reached` (`handle_request`).
    Errors never echo input.
    """
    from backend import plan_generation  # here: it loads COROS and Claude, which the API's cold start skips

    user_id, now = request.user_id, datetime.now(timezone.utc)
    today = _user_today(database, user_id)
    try:
        goal = plan_generation.goal_from_onboarding(request.body, today, now)
    except plan_generation.PlanInputsError:
        return Response(400, {"error": "bad plan settings"})  # fixed text: never echo the input
    profile = request.body["profile"]
    if not _valid_profile(profile):
        return Response(400, {"error": "bad plan settings"})
    if not database.execute("SELECT id FROM users WHERE id = ?", (user_id,)):
        return Response(404, {"error": "no profile"})
    state = read_coach_state(database, user_id, now)
    if "coros" not in state["connected_services"]:
        return Response(409, {"error": "accounts not connected"})
    if account_logins.gym_login_missing(state["connected_services"], goal["strength_days"]):
        return Response(409, {"error": "gym not connected"})
    jobs = state["jobs"]
    if jobs["pace_change_running"]:  # first: its re-plan still holds the old plan's runs
        return Response(409, {"error": "pace change running"})
    allowed = plan_generation.ANY_CURRENT_PLAN if request.body["goal"].get("replacePlan") is True else None
    try:
        replaces = plan_generation.check_no_current_plan(database, user_id, goal["first_day"], today, allowed)
    except plan_generation.PlanGenerationError:
        return Response(409, {"error": "plan exists"})
    if replaces:  # in goal_json (never returned or logged): the build retires or removes it in its own save
        goal = dict(goal, replaces_plan=replaces)
    if jobs["check_in_running"]:
        return Response(409, {"error": "check-in running"})
    run_id = plan_generation_runs.start_run(database, user_id, goal, now, limits_exempt=request.limits_exempt)
    if run_id is None:
        return Response(409, {"error": "already building"})
    # Heart rate is both keys or neither (`_valid_profile`); left out, her saved values stay.
    heart_rate = (profile["lthrBpm"], profile["maxHrBpm"]) if "lthrBpm" in profile else ()
    database.execute(  # only once the build is ours: a refused start leaves her profile as it was
        "UPDATE users SET age = ?, weight_kg = ?, height_cm = ?, sex = ?, running_background = ?,"
        " runs_per_week_now = ?, injuries_json = ?" + (", lthr_bpm = ?, max_hr_bpm = ?" if heart_rate else "")
        + " WHERE id = ?",
        (goal["age"], profile.get("weightKg"), profile.get("heightCm"), profile.get("sex"), goal["ability"],
         goal["runs_per_week_now"], json.dumps(goal["injuries"]), *heart_rate, user_id),
    )
    if failed := _start_worker(database, request.start_plan_generation, "plan_generation_runs", run_id,
                               "couldn't start the build"):
        return failed
    return Response(202, {"id": run_id, "status": "running", "step": "analysing"})


def post_plan_estimate(database: Database, request: Request) -> Response:
    """Roughly when a plan built from these onboarding answers would be ready, and whether that's by her goal date.

    Body: the plan build's (`post_plan_generate`), `profile` optional. Replies 200 {startDate (week 1's Monday),
    firstDay (her first day: `goal.startDate` moved up to the earliest, else startDate), earliestStartDate,
    latestStartDate (the days a start can be picked from, `plan_generation.start_range`), latestTargetDate,
    readyBy, fits, weeksLate, faster: {progression, readyBy, fits} | null} (`goal_date_estimate.estimate_ready_date`;
    readyBy null past 26 weeks; no targetDate always fits; a short week 1 counts as a full week). Read-only: no plan or logins needed, nothing written, no COROS, no Claude. Errors
    never echo input.
    """
    from backend import goal_date_estimate, plan_generation  # here: plan_generation loads COROS and Claude
    from backend.goal_run import read_easy_min_per_km

    body = request.body
    if isinstance(body, dict):
        body = {**body, "profile": body.get("profile") or {}}
    today, now = _user_today(database, request.user_id), datetime.now(timezone.utc)
    try:
        goal = plan_generation.goal_from_onboarding(body, today, now)
    except plan_generation.PlanInputsError:
        return Response(400, {"error": "bad plan settings"})  # fixed text: never echo the input
    if body["goal"].get("targetDate") is None:  # no date picked: the goal's default length isn't hers to miss
        goal = {**goal, "target_date": None}
    estimate = goal_date_estimate.estimate_ready_date(
        goal, read_easy_min_per_km(database, request.user_id, today))
    faster = estimate["faster"]
    earliest_start, latest_start = plan_generation.start_range(today, now)
    return Response(200, {
        "startDate": estimate["start_date"], "firstDay": goal["first_day"],
        "earliestStartDate": earliest_start.isoformat(), "latestStartDate": latest_start.isoformat(),
        "latestTargetDate": estimate["latest_target_date"],
        "readyBy": estimate["ready_by"], "fits": estimate["fits"], "weeksLate": estimate["weeks_late"],
        "faster": faster and {"progression": faster["progression"], "readyBy": faster["ready_by"],
                              "fits": faster["fits"]},
    })


def get_plan_generate(database: Database, request: Request) -> Response:
    """Her latest plan build: {id, status: running|done|failed, step}, or {status: none}."""
    run = plan_generation_runs.latest_run(database, request.user_id, datetime.now(timezone.utc))
    return Response(200, run or {"status": "none"})


def get_check_in(database: Database, request: Request) -> Response:
    """The missed-runs check-in: {checkIn: {due, missedInARow} | null, latest: {status, before?, after?} | null}.

    `latest` is her newest re-plan; `before`/`after` are the coming 7 days' planned {runs, easyRuns}. Never her reason."""
    user_id, now = request.user_id, datetime.now(timezone.utc)
    return Response(200, {"checkIn": check_in.check_in_state(database, user_id, _user_today(database, user_id), now),
                          "latest": check_in.latest_check_in(database, user_id, now)})


def post_check_in(database: Database, request: Request) -> Response:
    """"Adjust my plan" with her reason ({"reason": busy|low-energy|injury}): start the background re-plan.

    Replies 202 {id, status}; follow it with `GET /check-in`. 409 {error, code} when refused, nothing started:
    code is not_due, adjusted_tonight (the plan changed since Melbourne midnight), plan_building or running.
    Errors never echo the reason."""
    body = request.body
    if not isinstance(body, dict) or body.get("reason") not in check_in.REASONS:
        return Response(400, {"error": "bad reason"})
    user_id, now = request.user_id, datetime.now(timezone.utc)
    check_in_id, refusal = check_in.start_check_in(database, user_id, body["reason"], now,
                                                   limits_exempt=request.limits_exempt)
    if refusal:
        return Response(409, {"error": "can't check in", "code": refusal})
    if failed := _start_worker(database, request.start_check_in, "check_ins", check_in_id,
                               "couldn't start the check-in"):
        return failed
    return Response(202, {"id": check_in_id, "status": "running"})


def post_plan_pace(database: Database, request: Request) -> Response:
    """Change her active plan's pace from next Monday ({"progression": habit|balanced|goal_date, "maxRunMin": a whole
    20-180 or null}): start the background re-plan.

    Replies 202 {id, status}; follow it with `GET /plan/pace`. 409 {error, code} when refused, nothing started (codes:
    `pace_change.start_pace_change`'s). Errors never echo the input."""
    body = request.body
    if not isinstance(body, dict) or body.get("progression") not in PROGRESSIONS or "maxRunMin" not in body:
        return Response(400, {"error": "bad pace"})
    cap = body["maxRunMin"]
    if cap is not None and not valid_run_cap(cap):
        return Response(400, {"error": "bad pace"})
    user_id, now = request.user_id, datetime.now(timezone.utc)
    pace_change_id, refusal = pace_change.start_pace_change(database, user_id, body["progression"], cap, now,
                                                            limits_exempt=request.limits_exempt)
    if refusal:
        return Response(409, {"error": "can't change pace", "code": refusal})
    if failed := _start_worker(database, request.start_pace_change, "pace_changes", pace_change_id,
                               "couldn't start the pace change"):
        return failed
    ease_offer.quiet_after_easing(database, user_id, now)
    return Response(202, {"id": pace_change_id, "status": "running"})


def post_plan_pace_estimate(database: Database, request: Request) -> Response:
    """Whether her active plan at a picked pace ({"progression": habit|balanced|goal_date}) from next Monday still
    makes its goal date: 200 {hasGoalDate: false}, or {hasGoalDate: true, fits, weeksLate, readyBy (a Sunday, null
    past 26 weeks)} (`pace_change.estimate_pace`). A guide for Plan's pace sheet: plain code, read-only, no Claude.
    409 without an active plan. Errors never echo the input."""
    from backend.planned_workouts import read_active_plan

    body = request.body
    if not isinstance(body, dict) or body.get("progression") not in PROGRESSIONS:
        return Response(400, {"error": "bad pace"})
    user_id = request.user_id
    plan = read_active_plan(database, user_id)
    if plan is None:
        return Response(409, {"error": "no active plan", "code": "no_active_plan"})
    estimate = pace_change.estimate_pace(database, user_id, plan, body["progression"],
                                         _user_today(database, user_id))
    if estimate is None:
        return Response(200, {"hasGoalDate": False})
    return Response(200, {"hasGoalDate": True, "fits": estimate["fits"], "weeksLate": estimate["weeks_late"],
                          "readyBy": estimate["ready_by"]})


def get_plan_pace(database: Database, request: Request) -> Response:
    """Her latest pace change: {id, status: running|done|failed, progression, maxRunMin, fromDate?, before?, after?,
    goalShiftDays?, newTargetDate?} (`pace_change.latest_pace_change`), or {status: none}."""
    latest = pace_change.latest_pace_change(database, request.user_id, datetime.now(timezone.utc))
    return Response(200, latest or {"status": "none"})


def post_check_in_dismiss(database: Database, request: Request) -> Response:
    """"I'm fine": these misses no longer bring up the check-in. Replies {checkIn}."""
    user_id = request.user_id
    state = check_in.dismiss_check_in(database, user_id, _user_today(database, user_id), datetime.now(timezone.utc))
    return Response(200, {"checkIn": state})


def post_today_ease_offer_dismiss(database: Database, request: Request) -> Response:
    """"Not now" on Today's "ease the plan?" card: hidden until 2 more hard ratings. Replies {easeOffer: false}."""
    ease_offer.dismiss_ease_offer(database, request.user_id, datetime.now(timezone.utc))
    return Response(200, {"easeOffer": False})


PERIOD_START_MAX_DAYS_BACK = 365
_BAD_PERIOD_START = Response(400, {"error": "bad request body"})  # fixed text: never echo a date
_PERIOD_START_REFUSALS = {"not_found": Response(404, {"error": "not found"}),
                          "duplicate": Response(409, {"error": "already logged"})}
_HEALTH_CONNECTED = Response(409, {"error": "health connected"})
_HEALTH_NOT_CONNECTED = Response(409, {"error": "health not connected"})
_PERIOD_SOURCES = ("app", "health")


def _period_day_in_range(text: Any, today: date) -> date | None:
    """`text` as a period start day, a year back at most and never after her today, or None when refused."""
    day = parse_iso_date(text) if isinstance(text, str) else None
    if day is None or not today - timedelta(days=PERIOD_START_MAX_DAYS_BACK) <= day <= today:
        return None
    return day


def _period_start_day(database: Database, request: Request, today_by_default: bool) -> date | None:
    """The day in `{"date": "YYYY-MM-DD"}`, a year back at most and never after her today, or None when refused.
    With `today_by_default`, no body or no date means her today."""
    body = {} if request.body is None and today_by_default else request.body
    if not isinstance(body, dict):
        return None
    today = _user_today(database, request.user_id)
    if "date" not in body and today_by_default:
        return today
    return _period_day_in_range(body.get("date"), today)


def _health_connected(database: Database, request: Request) -> bool:
    return menstrual_cycle.read_period_source(database, request.user_id) == "health"


def get_period_starts(database: Database, request: Request) -> Response:
    """Her latest period starts, newest first, and where they come from now: {starts: [{id, date}], source:
    app|health}."""
    user_id = request.user_id
    return Response(200, {"starts": menstrual_cycle.read_period_starts(database, user_id),
                          "source": menstrual_cycle.read_period_source(database, user_id)})


def post_period_start(database: Database, request: Request) -> Response:
    """Log a period start (`{"date"?}`, her today by default) and reply 204. 409 when already logged, or while
    Apple Health is connected."""
    if _health_connected(database, request):
        return _HEALTH_CONNECTED
    day = _period_start_day(database, request, today_by_default=True)
    if day is None:
        return _BAD_PERIOD_START
    result = menstrual_cycle.add_period_start(database, request.user_id, day, datetime.now(timezone.utc))
    return _PERIOD_START_REFUSALS.get(result, Response(204))


def put_period_start(database: Database, request: Request) -> Response:
    """Fix a start's date (`{"date"}`), keeping its id, and reply 204. 404 for another user's or an unknown id,
    409 when the day is already logged or while Apple Health is connected."""
    if _health_connected(database, request):
        return _HEALTH_CONNECTED
    day = _period_start_day(database, request, today_by_default=False)
    if day is None:
        return _BAD_PERIOD_START
    result = menstrual_cycle.change_period_start(database, request.user_id, request.path_params["id"], day)
    return _PERIOD_START_REFUSALS.get(result, Response(204))


def delete_period_start(database: Database, request: Request) -> Response:
    """Delete one of her starts (204). 404 for another user's or an unknown id, 409 while Apple Health is
    connected."""
    if _health_connected(database, request):
        return _HEALTH_CONNECTED
    result = menstrual_cycle.delete_period_start(database, request.user_id, request.path_params["id"])
    return _PERIOD_START_REFUSALS.get(result, Response(204))


def put_period_source(database: Database, request: Request) -> Response:
    """Connect (`{"source": "health"}`) or disconnect (`"app"`) Apple Health for all her phones; reply 204.
    Saved starts stay either way."""
    source = request.body.get("source") if isinstance(request.body, dict) else None
    if source not in _PERIOD_SOURCES:
        return _BAD_PERIOD_START
    menstrual_cycle.set_period_source(database, request.user_id, source)
    return Response(204)


def put_health_period_starts(database: Database, request: Request) -> Response:
    """Apple Health's period starts of the last year (`{"dates": [...]}`), saved by
    `menstrual_cycle.sync_health_starts`'s rules; reply 204. Any bad date is a 400 with nothing saved; 409 when
    Health isn't connected (a stale phone after a disconnect)."""
    if not _health_connected(database, request):
        return _HEALTH_NOT_CONNECTED
    texts = request.body.get("dates") if isinstance(request.body, dict) else None
    if not isinstance(texts, list) or len(texts) > menstrual_cycle.HEALTH_SYNC_MAX_STARTS:
        return _BAD_PERIOD_START
    today = _user_today(database, request.user_id)
    days = [_period_day_in_range(text, today) for text in texts]
    if None in days:
        return _BAD_PERIOD_START
    window_start = today - timedelta(days=PERIOD_START_MAX_DAYS_BACK)
    menstrual_cycle.sync_health_starts(database, request.user_id, days, window_start, datetime.now(timezone.utc))
    return Response(204)


_BAD_SHOE = Response(400, {"error": "bad shoe"})  # fixed text: never echo her shoe's name


def _shoe_reply(database: Database, user_id: str) -> Response:
    """{shoe: {id, name, startingKm, startDate, km} | null}: the reply of both shoe addresses."""
    shoe = running_shoes.read_current_shoe(database, user_id)
    if not shoe:
        return Response(200, {"shoe": None})
    return Response(200, {"shoe": {
        "id": shoe["id"], "name": shoe["name"], "startingKm": shoe["starting_km"], "startDate": shoe["start_date"],
        "km": running_shoes.shoe_km(database, user_id, shoe),
    }})


def get_current_shoe(database: Database, request: Request) -> Response:
    """Her current pair of shoes, or null before she adds one."""
    return _shoe_reply(database, request.user_id)


def post_shoe(database: Database, request: Request) -> Response:
    """Add a pair (`{"name", "startingKm"?}`), retiring the current one; it counts runs from her today."""
    body = request.body
    if not isinstance(body, dict) or not isinstance(body.get("name"), str):
        return _BAD_SHOE
    name = body["name"].strip()
    starting_km = body.get("startingKm", 0)
    if (
        not 1 <= len(name) <= running_shoes.SHOE_NAME_MAX_CHARS
        or not name.isprintable()  # no newlines, tabs or other control characters
        or type(starting_km) not in (int, float)  # a bool is an int subclass: refused here
        or not 0 <= starting_km <= running_shoes.SHOE_STARTING_KM_MAX
    ):
        return _BAD_SHOE
    if not database.execute("SELECT id FROM users WHERE id = ?", (request.user_id,)):
        return Response(404, {"error": "no profile"})
    try:
        running_shoes.replace_shoe(database, request.user_id, name, starting_km,
                                   _user_today(database, request.user_id), datetime.now(timezone.utc))
    except (sqlite3.IntegrityError, TursoSqlError):  # another save made a current pair first: nothing saved
        return Response(409, {"error": "shoes changed"})
    return _shoe_reply(database, request.user_id)


_BAD_LOGIN = Response(400, {"error": "bad login"})  # fixed text: never echo a login
_LOGIN_FAILURES = {"refused": "login refused", "wrong region": "wrong region", "timeout": "login timed out", "unavailable": "service unavailable"}


def _accounts_reply(database: Database, user_id: str) -> Response:
    connected = account_logins.connected_services(database, user_id)
    return Response(200, {service: {"connected": connected.get(service) is not None,
                                    "connectedAt": connected.get(service)}
                          for service in account_logins.SERVICES})


def get_accounts(database: Database, request: Request) -> Response:
    """Which of COROS and Speediance she has connected, and when. Never the login itself."""
    return _accounts_reply(database, request.user_id)


def put_account(database: Database, request: Request) -> Response:
    """Replace her COROS or Speediance login: tried live first, saved only when the sign-in works.

    A COROS or Speediance account another person already uses is refused with 409 `account in use`.
    """
    service = request.path_params["service"]
    if service not in account_logins.SERVICES:
        return Response(404, {"error": "not found"})
    body = request.body if isinstance(request.body, dict) else {}
    email, password, region = body.get("email"), body.get("password"), body.get("region")
    if not (
        isinstance(email, str) and 0 < len(email) <= 254
        and isinstance(password, str) and 0 < len(password) <= 128
        and region in account_logins.REGIONS[service]
    ):
        return _BAD_LOGIN
    if not database.execute("SELECT id FROM users WHERE id = ?", (request.user_id,)):
        return Response(404, {"error": "no profile"})
    key_secrets = {account_logins.CREDS_KEY: request.creds_key}
    account_logins.require_creds_key(key_secrets)  # a missing key is a fast 503, before any live sign-in
    try:
        request.check_login(service, {"email": email, "password": password, "region": region})
    except Exception as error:  # the checker's own error type; only its `kind` is read, never its text
        kind = getattr(error, "kind", None)
        kind = kind if kind in _LOGIN_FAILURES else "unavailable"
        print(f"accounts: {service} login check failed ({kind})", file=sys.stderr)
        return Response(422, {"error": _LOGIN_FAILURES[kind]})
    # Each person's watch sync removes every `Cadence · ` entry, and GM2 pushes are named by date only, so one account
    # can't serve two people. Checked after the sign-in, so only the password's owner learns it.
    if account_logins.email_used_by_someone_else(
            database, key_secrets, request.user_id, service, email):
        return Response(409, {"error": "account in use"})
    account_logins.save_login(database, key_secrets, request.user_id, service,
                              email, password, region, datetime.now(timezone.utc).isoformat())
    return _accounts_reply(database, request.user_id)


Handler = Callable[[Database, Request], Response]

ROUTES: dict[str, Handler] = {
    "GET /me": get_me,
    "PATCH /me": update_me,
    "PUT /me/push-token": put_push_token,
    "POST /me/push-token/forget": forget_push_token,
    "GET /activities": get_activities,
    "GET /activities/{id}": get_activity,
    "GET /today": get_today,
    "GET /insights": get_insights,
    "GET /strength/exercises/{id}": get_strength_exercise,
    "POST /workouts": post_workout,
    "GET /workouts/{id}": get_workout,
    "GET /weather/{date}": get_weather,
    "POST /workouts/{id}/skip": post_workout_skip,
    "POST /workouts/{id}/done": post_workout_done,
    "GET /plan": get_plan,
    "POST /plan/pause": post_plan_pause,
    "POST /plan/resume": post_plan_resume,
    "POST /plan/strength-days": post_plan_strength_days,
    "POST /plan/strength-goal": post_plan_strength_goal,
    "POST /plan/pace": post_plan_pace,
    "GET /plan/pace": get_plan_pace,
    "POST /plan/pace/estimate": post_plan_pace_estimate,
    "POST /plan/hold-week": post_plan_hold_week,
    "POST /workouts/{id}/feedback": post_workout_feedback,
    "POST /workouts/{id}/reschedule": post_workout_reschedule,
    "POST /plan/generate": post_plan_generate,
    "POST /plan/estimate": post_plan_estimate,
    "GET /plan/generate": get_plan_generate,
    "GET /check-in": get_check_in,
    "POST /check-in": post_check_in,
    "POST /check-in/dismiss": post_check_in_dismiss,
    "POST /today/ease-offer/dismiss": post_today_ease_offer_dismiss,
    "GET /period-starts": get_period_starts,
    "POST /period-starts": post_period_start,
    "PUT /period-starts/source": put_period_source,  # before {id}: the first matching route wins
    "PUT /period-starts/health": put_health_period_starts,
    "PUT /period-starts/{id}": put_period_start,
    "DELETE /period-starts/{id}": delete_period_start,
    "GET /shoes/current": get_current_shoe,
    "POST /shoes": post_shoe,
    "GET /me/accounts": get_accounts,
    "PUT /me/accounts/{service}": put_account,
}


def _match(method: str, path: str) -> tuple[Handler, dict[str, str]] | None:
    """The route for `method` + `path`, with `{name}` segments filled in, or None."""
    segments = path.strip("/").split("/")
    for key, route in ROUTES.items():
        route_method, pattern = key.split(" ", 1)
        parts = pattern.strip("/").split("/")
        if route_method != method or len(parts) != len(segments):
            continue
        params = {}
        for part, segment in zip(parts, segments):
            if part.startswith("{") and part.endswith("}") and segment:
                params[part[1:-1]] = segment
            elif part != segment:
                break
        else:
            return route, params
    return None


def handle_request(
    database: Database, method: str, path: str, claims: dict[str, Any], body: Any, exempt_emails: frozenset[str],
    start_plan_generation: Callable[[str], None] = _no_plan_generation_starter,
    start_check_in: Callable[[str], None] = _no_check_in_starter,
    check_login: Callable[[str, dict], None] = _no_login_checker,
    creds_key: str = "",
    start_strength_fill: Callable[[str], None] = _no_strength_fill_starter,
    start_pace_change: Callable[[str], None] = _no_pace_change_starter,
) -> Response:
    """Check the login's claims, then run the matching route. `start_plan_generation` starts a background build,
    `start_check_in` a background check-in re-plan, `check_login` tries a COROS or Speediance login live and
    `creds_key` encrypts a saved one; `start_strength_fill` starts the job writing a plan's missing strength
    exercises, and `start_pace_change` a background pace change re-plan."""
    user_id = str(claims.get("sub") or "")
    if not user_id:
        return Response(401, {"error": "not logged in"})
    email = str(claims.get("email") or "")
    if str(claims.get("email_verified")).lower() != "true":
        return Response(403, {"error": "not allowed"})
    matched = _match(method.upper(), path)
    if matched is None:
        return Response(404, {"error": "not found"})
    route, params = matched
    request = Request(method.upper(), path, user_id, email, body, params, start_plan_generation, start_check_in,
                      check_login, creds_key, start_strength_fill, start_pace_change,
                      limits_exempt=coach_limits.is_exempt(email, exempt_emails))
    try:
        return route(database, request)
    except coach_limits.LimitReached as limit:  # any coach job's start: nothing was saved
        return Response(409, {"error": "limit reached", **limit.refusal})
