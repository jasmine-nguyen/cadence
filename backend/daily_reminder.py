"""The daily reminder: a push to her phone at her reminder time on days with a planned run. No AWS knowledge.

Sent through Expo's push service by the reminder Lambda every 15 minutes (`reminder_handler`). The message
is only the run's title and minutes plus fixed text: never its WHY TODAY line, the adjustment reason or any other
health text. The token and the message are never logged or put in errors.
"""

import json
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend import db
from backend.db import Database
from backend.planned_workouts import pick_day_workout, planned_minutes, read_active_plan, read_day_workouts

DEFAULT_TIMEZONE = "Australia/Melbourne"  # the users table's default
REMINDER_BODY = "Tap for why today"
WINDOW = timedelta(minutes=15)  # the schedule's period: each reminder time falls in exactly one run's window
EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"
EXPO_TIMEOUT_SECONDS = 10

Send = Callable[[str, str, str], None]  # (token, title, body)


class PushError(Exception):
    """Expo refused or couldn't take the push. Fixed text only: never the token or the message."""


class DeviceNotRegistered(PushError):
    """The token no longer reaches a phone (app deleted, notifications revoked): forget it."""


def user_zone(timezone_name: str | None) -> ZoneInfo:
    """Her time zone (Melbourne when unset or unknown)."""
    try:
        return ZoneInfo(timezone_name or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def local_today(timezone_name: str | None, now: datetime) -> date:
    """Her local date at `now` (aware; Melbourne when her zone is unset or unknown)."""
    return now.astimezone(user_zone(timezone_name)).date()


def read_due_reminder(database: Database, user_id: str, now: datetime) -> dict | None:
    """{tokens, title, body, local_date} when her reminder is due at `now` (aware), else None.

    Due: the reminder is on, a phone is registered, her local time is in [reminder time, + 15 min), it hasn't gone
    out today, the plan is active (not paused) and today has a planned run (a skipped day has none)."""
    rows = database.execute(
        "SELECT timezone, reminder_on, reminder_time, reminder_sent_on FROM users WHERE id = ?", (user_id,))
    tokens = [row["token"] for row in database.execute(
        "SELECT token FROM push_tokens WHERE user_id = ? ORDER BY token", (user_id,))]
    if not rows or not rows[0]["reminder_on"] or not rows[0]["reminder_time"] or not tokens:
        return None
    user = rows[0]
    local_now = now.astimezone(user_zone(user["timezone"]))
    hour, minute = (int(part) for part in user["reminder_time"].split(":"))
    # shortcut: the window doesn't cross midnight, so a time after 23:45 is never sent; the picker stops at 21:45.
    start = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    local_date = local_now.date().isoformat()
    if not start <= local_now < start + WINDOW or user["reminder_sent_on"] == local_date:
        return None
    if read_active_plan(database, user_id) is None:
        return None
    workout = pick_day_workout(read_day_workouts(database, user_id, local_date), ("planned",))
    if workout is None:
        return None
    minutes = planned_minutes(workout)
    title = f"{workout['title']} · {round(minutes)} min" if minutes else workout["title"]
    return {"tokens": tokens, "title": title, "body": REMINDER_BODY, "local_date": local_date}


def send_due_reminder(database: Database, user_id: str, now: datetime, send: Send) -> bool:
    """Send her reminder through `send` to each of her phones if it's due at `now`; whether it went.

    Claimed before sending, so two runs never both send: a failed send loses that day's reminder rather than
    doubling it. A failed phone doesn't stop her others; a dead one is forgotten, and the first failure is raised
    once all were tried."""
    due = read_due_reminder(database, user_id, now)
    if due is None:
        return False
    claimed = database.execute(
        "UPDATE users SET reminder_sent_on = ? WHERE id = ? AND (reminder_sent_on IS NULL OR reminder_sent_on <> ?)"
        " RETURNING id",
        (due["local_date"], user_id, due["local_date"]),
    )
    if not claimed:
        return False
    failure = None
    for token in due["tokens"]:
        try:
            send(token, due["title"], due["body"])
        except PushError as error:
            if isinstance(error, DeviceNotRegistered):
                database.execute("DELETE FROM push_tokens WHERE token = ? AND user_id = ?", (token, user_id))
            failure = failure or error
    if failure:
        raise failure
    return True


_opener = db.NO_REDIRECT_OPENER  # a redirect would send the token to a host nobody checked


def _is_device_not_registered(reply: dict) -> bool:
    """Expo names a dead token in the ticket's `details.error`, or as a top-level error."""
    ticket = reply.get("data") if isinstance(reply.get("data"), dict) else {}  # one message sent: one ticket
    if (ticket.get("details") or {}).get("error") == "DeviceNotRegistered":
        return True
    return any(isinstance(error, dict) and error.get("code") == "DeviceNotRegistered"
               for error in reply.get("errors") or [])


def send_expo_push(token: str, title: str, body: str) -> None:
    """One push through Expo's push service; tapping it opens Today. Raises PushError (fixed text) when refused."""
    payload = {"to": token, "title": title, "body": body, "sound": "default", "data": {"screen": "today"}}
    request = urllib.request.Request(
        EXPO_PUSH_URL, data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with _opener.open(request, timeout=EXPO_TIMEOUT_SECONDS) as response:
            raw = response.read()
    except urllib.error.HTTPError as error:
        raw = error.read() or b"{}"
        status = error.code
    except (urllib.error.URLError, TimeoutError, OSError):
        raise PushError("Expo push unreachable") from None
    else:
        status = 200
    try:
        reply = json.loads(raw)
    except ValueError:
        raise PushError(f"Expo push failed: HTTP {status}") from None
    reply = reply if isinstance(reply, dict) else {}
    if _is_device_not_registered(reply):
        raise DeviceNotRegistered("Expo push: device not registered")
    # shortcut: only the ticket is read; a dead phone that Apple reports later, in Expo's push receipts, keeps
    # failing silently. Upgrade if reminders stop arriving: save the ticket id and read getReceipts next tick.
    ticket = reply.get("data")
    if status != 200 or not isinstance(ticket, dict) or ticket.get("status") != "ok":
        raise PushError(f"Expo push failed: HTTP {status}")


@dataclass
class ReminderTick:
    """One tick's outcome: how many reminders went, and who failed (user id, error type; never the message)."""
    sent: int
    failed: list[tuple[str, str]]


def send_reminders_now(secrets: dict[str, str], now: datetime | None = None, send: Send = send_expo_push) -> ReminderTick:
    """Send every person's reminder that's due at `now` (default: the current time), each at their own time.
    One person's failure is recorded and the others still go; a dead token is forgotten (`send_due_reminder`)."""
    database = db.connect(secrets)
    now = now or datetime.now(timezone.utc)
    rows = database.execute("SELECT id FROM users WHERE reminder_on = 1 AND reminder_time IS NOT NULL"
                            " AND EXISTS (SELECT 1 FROM push_tokens WHERE user_id = users.id) ORDER BY id")
    tick = ReminderTick(sent=0, failed=[])
    for user_id in (row["id"] for row in rows):
        try:
            if send_due_reminder(database, user_id, now, send):
                tick.sent += 1
        except Exception as error:  # one person's failure never stops the others; the handler reports it
            tick.failed.append((user_id, type(error).__name__))
    return tick
