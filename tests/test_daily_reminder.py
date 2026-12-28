"""The daily reminder (`backend/daily_reminder.py`), with no AWS and no Expo.

Seam: `send_due_reminder(database, user_id, now, send)`. The sender is passed in (a fake here: Expo's push
service is the outside boundary); the database is real (`backend_db`: local SQLite and fake Turso).
"""

import io
import json
import urllib.error
from datetime import datetime, timezone

import pytest

from backend import daily_reminder
from backend.daily_reminder import send_due_reminder
from tests.support.core_rows import push_tokens, register_push_tokens, seed_user_with_plan, set_timezone

TOKEN = "ExponentPushToken[abcDEF123_-xyz]"
HEALTH_LINE = "Period started yesterday, so keep it gentle"  # a why-today line that must never leave Cadence

# Thu 3 Dec 2026 in Melbourne is AEDT (UTC+11): 07:00Z is 18:00 there.
AT_6PM = datetime(2026, 12, 3, 7, 0, tzinfo=timezone.utc)
AT_6_05PM = datetime(2026, 12, 3, 7, 5, tzinfo=timezone.utc)
AT_6_14PM = datetime(2026, 12, 3, 7, 14, tzinfo=timezone.utc)
AT_5_59PM = datetime(2026, 12, 3, 6, 59, tzinfo=timezone.utc)
AT_6_15PM = datetime(2026, 12, 3, 7, 15, tzinfo=timezone.utc)
# 06:00 Thu 3 Dec in Melbourne is still Wed 2 Dec in UTC.
AT_6AM = datetime(2026, 12, 2, 19, 0, tzinfo=timezone.utc)

TODAY = "2026-12-03"


def _easy_run(**columns):
    return {"day": TODAY, "title": "Easy run", "planned_duration_seconds": 1800, "why_today": HEALTH_LINE, **columns}


def _seed(database, workouts, reminder_time="18:00", tokens=(TOKEN,), reminder_on=1, **plan_overrides):
    user_id, _ = seed_user_with_plan(database, *workouts, **plan_overrides)
    database.execute("UPDATE users SET reminder_on = ?, reminder_time = ? WHERE id = ?",
                     (reminder_on, reminder_time, user_id))
    register_push_tokens(database, user_id, *tokens)
    return user_id


def test_a_reminder_naming_only_the_run_goes_once_at_her_time_on_run_days_and_never_on_rest_skipped_or_paused_days(
    backend_db,
):
    database = backend_db[0]

    due = [
        # (what's set up, workouts, user/plan settings, now, expected title)
        ("planned run at 6 PM", [_easy_run()], {}, AT_6PM, "Easy run · 30 min"),
        ("last minute of the window", [_easy_run()], {}, AT_6_14PM, "Easy run · 30 min"),
        ("a run she added, no plan run that day",
         [_easy_run(plan_id=None, title="Added run", planned_duration_seconds=1200)], {}, AT_6PM, "Added run · 20 min"),
        ("6 AM reminder uses her Melbourne date, not UTC's", [_easy_run()], {"reminder_time": "06:00"}, AT_6AM,
         "Easy run · 30 min"),
    ]
    for case, workouts, settings, now, title in due:
        user_id = _seed(database, workouts, **settings)
        sent = []
        assert send_due_reminder(database, user_id, now, lambda *message: sent.append(message)) is True, case
        assert sent == [(TOKEN, title, "Tap for why today")], case
        assert HEALTH_LINE not in repr(sent), case

        # Already sent today: a later run inside the window sends nothing.
        again = []
        assert send_due_reminder(database, user_id, AT_6_05PM if now != AT_6AM else now,
                                 lambda *message: again.append(message)) is False, case
        assert again == [], case

    not_due = [
        ("a minute early", [_easy_run()], {}, AT_5_59PM),
        ("15 minutes late", [_easy_run()], {}, AT_6_15PM),
        ("rest day", [_easy_run(day="2026-12-04")], {}, AT_6PM),
        # [A3] a walk she added is no run day: no reminder
        ("only a walk she added", [_easy_run(plan_id=None, type="walk", title="Added walk")], {}, AT_6PM),
        ("skipped day", [_easy_run(status="skipped", skip_reason="too-busy")], {}, AT_6PM),
        ("plan paused", [_easy_run()], {"status": "paused", "paused_on": "2026-12-01"}, AT_6PM),
        ("reminder switched off, time kept", [_easy_run()], {"reminder_on": 0}, AT_6PM),
        ("no phone registered", [_easy_run()], {"tokens": ()}, AT_6PM),
    ]
    for case, workouts, settings, now in not_due:
        user_id = _seed(database, workouts, **settings)
        sent = []
        assert send_due_reminder(database, user_id, now, lambda *message: sent.append(message)) is False, case
        assert sent == [], case


def test_two_ticks_racing_send_one_reminder_and_one_sent_yesterday_doesnt_hold_today(backend_db):
    # [A1] The claim is the only guard once both ticks have read "not sent yet".
    database = backend_db[0]
    user_id = _seed(database, [_easy_run()])
    sent = []

    class OtherTickClaimsFirst:  # the other tick sends between this tick's read and its claim
        raced = False

        def execute(self, sql, params=()):
            if sql.startswith("UPDATE users SET reminder_sent_on") and not self.raced:
                self.raced = True
                send_due_reminder(database, user_id, AT_6_05PM, lambda *message: sent.append(("other", message)))
            return database.execute(sql, params)

    assert send_due_reminder(OtherTickClaimsFirst(), user_id, AT_6PM, lambda *message: sent.append(("this", message))) \
        is False
    assert [who for who, _ in sent] == ["other"]

    # [A2] Yesterday's reminder doesn't hold today's.
    database.execute("UPDATE users SET reminder_sent_on = '2026-12-02' WHERE id = ?", (user_id,))
    today = []
    assert send_due_reminder(database, user_id, AT_6PM, lambda *message: today.append(message)) is True
    assert today == [(TOKEN, "Easy run · 30 min", "Tap for why today")]


def test_the_reminder_uses_her_saved_time_zone_and_names_the_run_she_has_that_day(backend_db):
    database = backend_db[0]
    intervals = '[{"duration_minutes": 10}, {"repeat": 3, "steps": [{"duration_minutes": 5}]}, {"duration_minutes": 10}]'
    cases = [
        # (what's set up, workouts, her time zone, now, expected title)
        # [A3] 18:00 in London is 18:00Z, when it's already 05:00 Fri in Melbourne.
        ("London time zone", [_easy_run()], "Europe/London", datetime(2026, 12, 3, 18, 0, tzinfo=timezone.utc),
         "Easy run · 30 min"),
        ("unknown zone falls back to Melbourne", [_easy_run()], "Not/AZone", AT_6PM, "Easy run · 30 min"),
        # [A4] minutes come from the run's steps first, as everywhere else.
        ("minutes from the steps", [_easy_run(title="Intervals", steps_json=intervals, planned_duration_seconds=None)],
         None, AT_6PM, "Intervals · 35 min"),
        ("an added run by distance has no minutes",
         [_easy_run(plan_id=None, title="Added run", planned_duration_seconds=None, planned_distance_km=3.0)], None, AT_6PM,
         "Added run"),
        # [A5] a skipped plan run doesn't hide a run she added on that day.
        ("added run on a skipped day",
         [_easy_run(status="skipped", skip_reason="too-busy"),
          _easy_run(plan_id=None, title="Added run", planned_duration_seconds=1200)], None, AT_6PM, "Added run · 20 min"),
    ]
    for case, workouts, zone, now, title in cases:
        user_id = _seed(database, workouts)
        if zone:
            set_timezone(database, user_id, zone)
        sent = []
        assert send_due_reminder(database, user_id, now, lambda *message: sent.append(message)) is True, case
        assert sent == [(TOKEN, title, "Tap for why today")], case


def test_a_run_today_already_saved_done_missed_or_replaced_isnt_reminded(backend_db):
    # [A6] Only a still-planned run today is reminded (a run saved done/missed, e.g. by a late nightly rerun, isn't;
    # a strength day, saved in the same table, is no run).
    database = backend_db[0]
    for case, workouts in [
        ("done", [_easy_run(status="completed", coros_activity_id="act-1", actual_duration_seconds=1700)]),
        ("missed", [_easy_run(status="missed")]),
        ("replaced", [_easy_run(status="replaced")]),
        ("a strength day only", [_easy_run(type="strength", session_type="legs", title="Leg strength")]),
    ]:
        user_id = _seed(database, workouts)
        sent = []
        assert send_due_reminder(database, user_id, AT_6PM, lambda *message: sent.append(message)) is False, case
        assert sent == [], case


def _http_error(status, body):
    return urllib.error.HTTPError(daily_reminder.EXPO_PUSH_URL, status, "error", {}, io.BytesIO(body))


def test_expo_refusals_raise_fixed_errors_that_never_carry_the_token_or_the_run(monkeypatch):
    # [A7] HTTP errors, web pages and odd replies all fail the tick, with text safe to log.
    page = b"<p>Easy run</p>"
    replies = [
        # (what Expo did, its reply bytes or the error raised, the error class expected, its text)
        ("400 with errors naming the token",
         _http_error(400, json.dumps({"errors": [{"code": "VALIDATION_ERROR", "message": f"{TOKEN} bad"}]}).encode()),
         daily_reminder.PushError, "Expo push failed: HTTP 400, VALIDATION_ERROR"),
        ("a refused ticket", json.dumps({"data": {"status": "error", "message": f"{TOKEN} bad",
                                                  "details": {"error": "InvalidCredentials"}}}).encode(),
         daily_reminder.PushError, "Expo push failed: HTTP 200, InvalidCredentials"),
        ("a code that quotes the token", json.dumps({"errors": [{"code": TOKEN}]}).encode(),
         daily_reminder.PushError, "Expo push failed: HTTP 200, no error code"),
        ("500 web page", _http_error(500, page), daily_reminder.PushError, "Expo push failed: HTTP 500"),
        ("429 empty body", _http_error(429, b""), daily_reminder.PushError,
         "Expo push failed: HTTP 429, no error code"),
        ("200 but not JSON", page, daily_reminder.PushError, "Expo push failed: HTTP 200"),
        ("200 with a list of tickets", json.dumps({"data": [{"status": "ok"}]}).encode(), daily_reminder.PushError,
         "Expo push failed: HTTP 200, no error code"),
        ("200 JSON array", b"[]", daily_reminder.PushError, "Expo push failed: HTTP 200, no error code"),
        ("dead phone reported with HTTP 400",
         _http_error(400, json.dumps({"errors": [{"code": "DeviceNotRegistered"}]}).encode()),
         daily_reminder.DeviceNotRegistered, "Expo push: device not registered"),
    ]
    for case, reply, expected, text in replies:
        class FakeExpo:  # Expo's push service: the outside boundary
            def open(self, request, timeout, reply=reply):
                if isinstance(reply, Exception):
                    raise reply
                return io.BytesIO(reply)

        monkeypatch.setattr(daily_reminder, "_opener", FakeExpo())
        with pytest.raises(daily_reminder.PushError) as error_info:
            daily_reminder.send_expo_push(TOKEN, "Easy run · 30 min", "Tap for why today")
        assert type(error_info.value) is expected, case
        assert str(error_info.value) == text, case


def test_each_tick_reminds_every_person_at_their_own_time_and_one_failed_push_doesnt_stop_the_others(
    backend_db, monkeypatch
):
    from backend import db

    database = backend_db[0]
    monkeypatch.setattr(db, "connect", lambda secrets, *args, **kwargs: database)
    morning_token, evening_token = "ExponentPushToken[morning]", "ExponentPushToken[evening]"
    morning = _seed(database, [_easy_run()], reminder_time="07:00", tokens=(morning_token,))
    evening = _seed(database, [_easy_run(title="Tempo run", planned_duration_seconds=2400)], reminder_time="18:00",
                    tokens=(evening_token,))
    at_7_05am = datetime(2026, 12, 2, 20, 5, tzinfo=timezone.utc)  # 07:05 Thu 3 Dec in Melbourne

    # Each person is reminded only inside their own window.
    for now, expected in [
        (at_7_05am, [(morning_token, "Easy run · 30 min", "Tap for why today")]),
        (AT_6_05PM, [(evening_token, "Tempo run · 40 min", "Tap for why today")]),
    ]:
        sent = []
        tick = daily_reminder.send_reminders_now({}, now=now, send=lambda *message: sent.append(message))
        assert sent == expected, now
        assert (tick.sent, tick.failed) == (1, []), now

    # Both due at once: a dead phone for one is forgotten and reported, and the other is still reminded.
    database.execute("UPDATE users SET reminder_time = '18:00', reminder_sent_on = NULL WHERE id IN (?, ?)",
                     (morning, evening))
    for dead_token, dead_user, live_token, live_user in [
        (morning_token, morning, evening_token, evening),
        (evening_token, evening, morning_token, morning),
    ]:
        database.execute("UPDATE users SET reminder_sent_on = NULL WHERE id IN (?, ?)", (morning, evening))
        register_push_tokens(database, morning, morning_token)
        register_push_tokens(database, evening, evening_token)
        sent = []

        def send(token, title, body, dead_token=dead_token, sent=sent):
            if token == dead_token:
                raise daily_reminder.DeviceNotRegistered("Expo push: device not registered")
            sent.append(token)

        tick = daily_reminder.send_reminders_now({}, now=AT_6_05PM, send=send)
        assert sent == [live_token], dead_user
        assert (tick.sent, tick.failed) == (1, [(dead_user, "DeviceNotRegistered: Expo push: device not registered")]), dead_user
        tokens = {user_id: push_tokens(database, user_id) for user_id in (morning, evening)}
        assert tokens == {dead_user: [], live_user: [live_token]}, dead_user


def test_her_reminder_goes_once_to_each_of_her_phones_and_a_dead_phone_is_forgotten_without_stopping_the_other(
    backend_db,
):
    database = backend_db[0]
    phone, tablet = "ExponentPushToken[phone]", "ExponentPushToken[tablet]"
    user_id = _seed(database, [_easy_run()], tokens=(phone, tablet))
    sent = []
    assert send_due_reminder(database, user_id, AT_6PM, lambda *message: sent.append(message)) is True
    assert sent == [(phone, "Easy run · 30 min", "Tap for why today"), (tablet, "Easy run · 30 min", "Tap for why today")]
    # Claimed once for the person, not per phone: a later tick sends neither again.
    assert send_due_reminder(database, user_id, AT_6_05PM, lambda *message: sent.append(message)) is False
    assert len(sent) == 2

    # Tomorrow the phone is dead: the tablet still gets it, only the phone is forgotten, and the failure is raised.
    database.execute("UPDATE users SET reminder_sent_on = '2026-12-02' WHERE id = ?", (user_id,))
    delivered = []

    def send(token, title, body):
        if token == phone:
            raise daily_reminder.DeviceNotRegistered("Expo push: device not registered")
        delivered.append(token)

    with pytest.raises(daily_reminder.DeviceNotRegistered):
        send_due_reminder(database, user_id, AT_6PM, send)
    assert delivered == [tablet]
    assert push_tokens(database, user_id) == [tablet]
