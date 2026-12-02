"""The daily reminder (`backend/daily_reminder.py`), with no AWS and no Expo.

Seam: `send_due_reminder(database, user_id, now, send)`. The sender is passed in (a fake here: Expo's push
service is the outside boundary); the database is real (`backend_db`: local SQLite and fake Turso).
"""

from datetime import datetime, timezone

from backend.daily_reminder import send_due_reminder
from tests.support.core_rows import seed_user_with_plan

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
    return {"day": TODAY, "title": "Easy run", "planned_duration_s": 1800, "why_today": HEALTH_LINE, **columns}


def _seed(database, workouts, reminder_time="18:00", push_token=TOKEN, **plan_overrides):
    user_id, _ = seed_user_with_plan(database, *workouts, **plan_overrides)
    database.execute(
        "UPDATE users SET reminder_time = ?, push_token = ? WHERE id = ?", (reminder_time, push_token, user_id)
    )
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
         [_easy_run(plan_id=None, title="Added run", planned_duration_s=1200)], {}, AT_6PM, "Added run · 20 min"),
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
        ("skipped day", [_easy_run(status="skipped", skip_reason="too-busy")], {}, AT_6PM),
        ("plan paused", [_easy_run()], {"status": "paused", "paused_on": "2026-12-01"}, AT_6PM),
        ("reminder switched off", [_easy_run()], {"reminder_time": None}, AT_6PM),
        ("no phone registered", [_easy_run()], {"push_token": None}, AT_6PM),
    ]
    for case, workouts, settings, now in not_due:
        user_id = _seed(database, workouts, **settings)
        sent = []
        assert send_due_reminder(database, user_id, now, lambda *message: sent.append(message)) is False, case
        assert sent == [], case
