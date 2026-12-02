"""Recovery signals: saving the nightly COROS daily numbers, one row per user per day.

Runs on both back ends (`backend_db`: local SQLite and fake Turso).
"""

import json
from datetime import datetime, timezone

from backend import db
from backend.recovery_signals import save_daily_signals
from tests.support.core_rows import new_id, user_row

FIRST_SAVE = datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc)
RERUN = datetime(2026, 12, 3, 22, 30, tzinfo=timezone.utc)


def _new_user(database):
    user_id = new_id()
    database.execute(*user_row(user_id))
    return user_id


def _day(date, sleep_hrv=31.7, rhr=57):
    return {"date": date, "sleep_hrv": sleep_hrv, "hrv_baseline": 30.4, "hrv_range": [24, 27, 33, 37], "rhr": rhr,
            "training_load": 42, "load_ratio": 1.23}


def _rows(database):
    return database.execute(
        "SELECT user_id, date, sleep_hrv, hrv_range_json, rhr, updated_at FROM daily_signals ORDER BY user_id, date"
    )


def test_days_without_a_real_date_are_left_out_and_the_rest_of_the_week_is_still_saved(backend_db):
    # [A2] COROS sends a day with no date, an empty date or one it couldn't name: only real days are saved.
    database = backend_db[0]
    db.apply_migrations(database)
    user_id = _new_user(database)
    days = [_day("2026-12-01"), _day(None), _day(""), _day("2026-13-40"), {"sleep_hrv": 30.0}, _day("2026-12-03")]

    save_daily_signals(database, user_id, days, FIRST_SAVE)

    assert [row["date"] for row in _rows(database)] == ["2026-12-01", "2026-12-03"], backend_db[1]

    save_daily_signals(database, user_id, [_day(None)], RERUN)  # nothing to save: no error, nothing changed
    save_daily_signals(database, user_id, [], RERUN)

    assert [row["updated_at"] for row in _rows(database)] == [FIRST_SAVE.isoformat()] * 2


def test_a_rerun_overwrites_only_that_users_day_and_another_users_same_day_is_kept(backend_db):
    # [A3] The row key is (user, date): her rerun replaces her day (values and saved time), never someone else's.
    database = backend_db[0]
    db.apply_migrations(database)
    jas, other = _new_user(database), _new_user(database)
    save_daily_signals(database, jas, [_day("2026-12-03")], FIRST_SAVE)
    save_daily_signals(database, other, [_day("2026-12-03", sleep_hrv=44.0, rhr=50)], FIRST_SAVE)

    save_daily_signals(database, jas, [_day("2026-12-03", sleep_hrv=25.5, rhr=63) | {"hrv_range": None}], RERUN)

    expected = {
        jas: {"user_id": jas, "date": "2026-12-03", "sleep_hrv": 25.5, "hrv_range_json": None, "rhr": 63,
              "updated_at": RERUN.isoformat()},
        other: {"user_id": other, "date": "2026-12-03", "sleep_hrv": 44.0, "hrv_range_json": json.dumps([24, 27, 33, 37]),
                "rhr": 50, "updated_at": FIRST_SAVE.isoformat()},
    }
    assert _rows(database) == [expected[user] for user in sorted(expected)], backend_db[1]
