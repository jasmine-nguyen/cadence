"""The app's server addresses: one function per address, listed in `ROUTES`. No AWS knowledge.

`handle_request` checks the login, then calls the route. The user always comes from the
login's `sub`, never from the request. Only the allowed, verified email is served: the
nightly job needs exactly one user, so a stranger's login must never create a row.

To add an address: write `def get_thing(database, request) -> Response`, add one line to
`ROUTES` (e.g. `"GET /workouts/{id}": get_workout`; `{id}` lands in `request.path_params`),
and test it in `tests/test_app_api.py`. The API Gateway route is `$default`, so no
Terraform change is needed.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend import activity_history, workout_feedback, workout_reschedule
from backend.db import Database
from backend.plan_overview import build_plan_overview
from backend.plan_pause import PlanPauseError, earliest_move_day, nightly_check_done, pause_plan, resume_plan
from backend.today_summary import build_today
from backend.workout_detail import build_workout, skip_workout

_DEFAULT_TIMEZONE = "Australia/Melbourne"  # the users table's default


@dataclass(frozen=True)
class Request:
    method: str
    path: str
    user_id: str  # the login's `sub`
    email: str
    body: Any
    path_params: dict[str, str]


@dataclass(frozen=True)
class Response:
    status: int
    body: Any = None


def get_me(database: Database, request: Request) -> Response:
    """Jas's profile, created from her login on the first call."""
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


def _profile(database: Database, user_id: str) -> dict[str, Any]:
    """The `/me` reply for an existing row."""
    row = database.execute(
        "SELECT id, email, timezone, units, reminder_time, shoe_threshold_km, age, weight_kg, height_cm, sex"
        " FROM users WHERE id = ?",
        (user_id,),
    )[0]
    return {
        "id": row["id"],
        "email": row["email"],
        "timezone": row["timezone"],
        "units": row["units"],
        "reminderTime": row["reminder_time"],
        "shoeThresholdKm": row["shoe_threshold_km"],
        "age": row["age"],
        "weightKg": row["weight_kg"],
        "heightCm": row["height_cm"],
        "sex": row["sex"],
    }


# The only settings `PATCH /me` may change: reply key → column. Column names come from here, never the request.
_SETTINGS_COLUMNS = {"units": "units", "reminderTime": "reminder_time", "shoeThresholdKm": "shoe_threshold_km"}
_REMINDER_TIME = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")  # ASCII digits only: \d takes any script's


def _valid_setting(key: str, value: Any) -> bool:
    if key == "units":
        return value in ("km", "mi")
    if key == "reminderTime":  # None turns the reminder off
        return value is None or (isinstance(value, str) and _REMINDER_TIME.fullmatch(value) is not None)
    # shoeThresholdKm: the Settings slider's range and step.
    return type(value) is int and 300 <= value <= 800 and value % 10 == 0


def update_me(database: Database, request: Request) -> Response:
    """Save the given settings (units, reminder time, shoe threshold) and reply with the profile."""
    change = request.body
    if (
        not isinstance(change, dict)
        or not change
        or any(key not in _SETTINGS_COLUMNS or not _valid_setting(key, value) for key, value in change.items())
    ):
        return Response(400, {"error": "bad settings"})  # fixed text: never echo the input
    if not database.execute("SELECT id FROM users WHERE id = ?", (request.user_id,)):
        return Response(404, {"error": "no profile"})
    assignments = ", ".join(f"{_SETTINGS_COLUMNS[key]} = ?" for key in change)
    database.execute(f"UPDATE users SET {assignments} WHERE id = ?", (*change.values(), request.user_id))
    return Response(200, _profile(database, request.user_id))


def _units(database: Database, user_id: str) -> str:
    """Her saved Units setting, 'km' without a users row (the column's default)."""
    rows = database.execute("SELECT units FROM users WHERE id = ?", (user_id,))
    return rows[0]["units"] if rows and rows[0]["units"] else "km"


def get_activities(database: Database, request: Request) -> Response:
    """The Activities list: totals and done runs by month, newest first."""
    units = _units(database, request.user_id)
    return Response(200, activity_history.list_activities(database, request.user_id, units))


def get_activity(database: Database, request: Request) -> Response:
    """One done run's page. Another user's, a not-done or an unknown id is 404."""
    activity = activity_history.get_activity(
        database, request.user_id, request.path_params["id"], _units(database, request.user_id)
    )
    return Response(200, activity) if activity else Response(404, {"error": "not found"})


def _user_today(database: Database, user_id: str) -> date:
    """Today in her time zone (Melbourne when unset or unknown)."""
    rows = database.execute("SELECT timezone FROM users WHERE id = ?", (user_id,))
    try:
        zone = ZoneInfo(rows[0]["timezone"] if rows and rows[0]["timezone"] else _DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo(_DEFAULT_TIMEZONE)
    return datetime.now(zone).date()


def get_today(database: Database, request: Request) -> Response:
    """The Today screen, for today in her time zone. Writes nothing."""
    return Response(200, build_today(database, request.user_id, _user_today(database, request.user_id)))


def get_workout(database: Database, request: Request) -> Response:
    """Workout Detail for one of her plan's runs. A replaced, unplanned, unknown or other user's run is 404."""
    user_id = request.user_id
    workout = build_workout(database, user_id, request.path_params["id"], _user_today(database, user_id))
    return Response(200, workout) if workout else Response(404, {"error": "not found"})


def post_workout_skip(database: Database, request: Request) -> Response:
    """Skip one of her planned runs with a reason (`{"reason": ...}`) and return its refreshed detail."""
    if not isinstance(request.body, dict):
        return Response(400, {"error": "expected a JSON object"})
    user_id = request.user_id
    status, body = skip_workout(
        database, user_id, request.path_params["id"], request.body.get("reason"), _user_today(database, user_id)
    )
    return Response(status, body)


def _plan_reply(database: Database, user_id: str, today: date) -> dict[str, Any]:
    """The Plan reply, plus `earliestMoveDate` (the first day a run can be moved to) when there's a plan."""
    plan = build_plan_overview(database, user_id, today)
    if plan.get("state") == "none":
        return plan
    return {**plan, "earliestMoveDate": earliest_move_day(datetime.now(timezone.utc), today).isoformat()}


def get_plan(database: Database, request: Request) -> Response:
    """The Plan screen: the whole plan by week, for today in her time zone. Writes nothing."""
    return Response(200, _plan_reply(database, request.user_id, _user_today(database, request.user_id)))


_PAUSE_DAYS = {"1week": 7, "2weeks": 14, "until-resume": None}  # the pause sheet's choices → days until back


def post_plan_pause(database: Database, request: Request) -> Response:
    """Pause the active plan from today (`{"duration": ...}`) and reply with the refreshed plan.

    1 and 2 weeks save the last day off, so the nightly check resumes the plan by itself.
    """
    body = request.body
    if not isinstance(body, dict) or not isinstance(body.get("duration"), str) or body["duration"] not in _PAUSE_DAYS:
        return Response(400, {"error": "bad pause"})  # fixed text: never echo the input
    user_id = request.user_id
    today = _user_today(database, user_id)
    days = _PAUSE_DAYS[body["duration"]]
    try:
        pause_plan(database, user_id, today, today + timedelta(days=days) if days else None)
    except PlanPauseError:
        return Response(409, {"error": "can't pause"})
    return Response(200, _plan_reply(database, user_id, today))


def post_plan_resume(database: Database, request: Request) -> Response:
    """Resume the paused plan from tomorrow (the day after from 22:00 Melbourne) and reply with the refreshed plan.

    `resumedFrom` is the first day back.
    """
    user_id = request.user_id
    today = _user_today(database, user_id)
    first_day = earliest_move_day(datetime.now(timezone.utc), today)
    try:
        resume_plan(database, user_id, today, first_day)
    except PlanPauseError:
        return Response(409, {"error": "can't resume"})
    return Response(200, {**_plan_reply(database, user_id, today), "resumedFrom": first_day.isoformat()})


def post_workout_feedback(database: Database, request: Request) -> Response:
    """Save how her done run felt: {"felt": "easy"|"just_right"|"hard", "note"?: text}. Saving again overwrites.

    The reply carries her next planned run (`nextUp`, null when none). Errors never echo the note.
    """
    body = request.body
    if not isinstance(body, dict) or body.get("felt") not in workout_feedback.FELT_VALUES:
        return Response(400, {"error": "bad request body"})
    note = body.get("note")
    if note is not None and not isinstance(note, str):
        return Response(400, {"error": "bad request body"})
    note = (note or "").strip() or None
    if note and len(note) > workout_feedback.NOTE_MAX_CHARS:
        return Response(400, {"error": "bad request body"})
    result = workout_feedback.save_feedback(
        database, request.user_id, request.path_params["id"], body["felt"], note, datetime.now(timezone.utc))
    if result == "not_found":
        return Response(404, {"error": "not found"})
    if result == "not_done":
        return Response(409, {"error": "workout not done"})
    next_up = workout_feedback.next_planned_workout(
        database, request.user_id, _user_today(database, request.user_id))
    return Response(200, {"felt": body["felt"], "note": note, "nextUp": next_up})


def post_workout_reschedule(database: Database, request: Request) -> Response:
    """Move her planned run to another day of its week (`{"date": "YYYY-MM-DD"}`), swapping with a planned run
    already there, and reply with the refreshed plan.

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
    return Response(200, {**_plan_reply(database, user_id, today), **result,
                          "watchUpdate": "tomorrow_night" if nightly_check_done(now) else "tonight"})


Handler = Callable[[Database, Request], Response]

ROUTES: dict[str, Handler] = {
    "GET /me": get_me,
    "PATCH /me": update_me,
    "GET /activities": get_activities,
    "GET /activities/{id}": get_activity,
    "GET /today": get_today,
    "GET /workouts/{id}": get_workout,
    "POST /workouts/{id}/skip": post_workout_skip,
    "GET /plan": get_plan,
    "POST /plan/pause": post_plan_pause,
    "POST /plan/resume": post_plan_resume,
    "POST /workouts/{id}/feedback": post_workout_feedback,
    "POST /workouts/{id}/reschedule": post_workout_reschedule,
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
    database: Database, method: str, path: str, claims: dict[str, Any], body: Any, allowed_email: str
) -> Response:
    """Check the login's claims, then run the matching route."""
    user_id = str(claims.get("sub") or "")
    if not user_id:
        return Response(401, {"error": "not logged in"})
    email = str(claims.get("email") or "")
    allowed = allowed_email.strip().lower()
    if not allowed or email.lower() != allowed or str(claims.get("email_verified")).lower() != "true":
        return Response(403, {"error": "not allowed"})
    matched = _match(method.upper(), path)
    if matched is None:
        return Response(404, {"error": "not found"})
    route, params = matched
    return route(database, Request(method.upper(), path, user_id, email, body, params))
