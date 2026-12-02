"""Recovery signals: saving the nightly COROS daily numbers, one row per user per day, and summarising them.

The database tests run on both back ends (`backend_db`: local SQLite and fake Turso).
"""

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from backend.recovery_signals import has_session_to_ease, read_daily_signals, save_daily_signals, summarise_recovery
from tests.support.core_rows import new_user

FIRST_SAVE = datetime(2026, 12, 3, 22, 0, tzinfo=timezone.utc)
RERUN = datetime(2026, 12, 3, 22, 30, tzinfo=timezone.utc)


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
    user_id = new_user(database)
    days = [_day("2026-12-01"), _day(None), _day(""), _day("2026-13-40"), {"sleep_hrv": 30.0}, _day("2026-12-03")]

    save_daily_signals(database, user_id, days, FIRST_SAVE)

    assert [row["date"] for row in _rows(database)] == ["2026-12-01", "2026-12-03"], backend_db[1]

    save_daily_signals(database, user_id, [_day(None)], RERUN)  # nothing to save: no error, nothing changed
    save_daily_signals(database, user_id, [], RERUN)

    assert [row["updated_at"] for row in _rows(database)] == [FIRST_SAVE.isoformat()] * 2


def test_a_rerun_overwrites_only_that_users_day_and_another_users_same_day_is_kept(backend_db):
    # [A3] The row key is (user, date): her rerun replaces her day (values and saved time), never someone else's.
    database = backend_db[0]
    jas, other = new_user(database), new_user(database)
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


TODAY = date(2026, 12, 3)


def _week(*changes):
    """7 days to TODAY (oldest first) with her normal numbers; each change is (days back, {field: value})."""
    days = [{"date": (TODAY - timedelta(days=back)).isoformat(), "sleep_hrv": 31.7, "hrv_baseline": 30.4, "rhr": 57,
             "load_ratio": 1.23} for back in range(6, -1, -1)]
    for back, values in changes:
        days[6 - back].update(values)
    return days


_LOW_HRV = {"sleep_hrv": 27.0, "hrv_baseline": 30.4}  # 89% of her baseline
SUMMARY_CASES = {
    # (days, signs)
    "her_normal_week": (_week(), []),
    "hrv_low_2_of_the_last_3_nights": (_week((0, _LOW_HRV), (2, _LOW_HRV)), ["hrv_low"]),
    "hrv_at_exactly_90_percent_isnt_low": (_week(*[(back, {"sleep_hrv": 27.0, "hrv_baseline": 30.0})
                                                   for back in range(3)]), []),
    "hrv_low_1_of_the_last_3_nights": (_week((0, _LOW_HRV)), []),
    "hrv_low_only_3_and_4_nights_ago": (_week((3, _LOW_HRV), (4, _LOW_HRV)), []),
    "rhr_5_over_the_earlier_average": (_week((0, {"rhr": 62})), ["rhr_up"]),
    "rhr_just_under_5_over": (_week((0, {"rhr": 61.9})), []),
    "rhr_missing_today_uses_yesterdays": (_week((0, {"rhr": None}), (1, {"rhr": 62})), ["rhr_up"]),
    "rhr_with_only_2_earlier_days": (_week(*[(back, {"rhr": None}) for back in range(2, 6)], (0, {"rhr": 70})), []),
    "load_ratio_at_the_limit": (_week((0, {"load_ratio": 1.5})), ["load_ratio_high"]),
    "load_ratio_just_under": (_week((0, {"load_ratio": 1.49})), []),
    "load_ratio_missing_today_uses_yesterdays": (_week((0, {"load_ratio": None}), (1, {"load_ratio": 1.6})),
                                                 ["load_ratio_high"]),
    "load_ratio_high_only_2_days_ago": (_week((0, {"load_ratio": None}), (1, {"load_ratio": None}),
                                              (2, {"load_ratio": 1.6})), []),
    "every_sign_at_once": (_week((0, dict(_LOW_HRV, rhr=63, load_ratio=1.7)), (1, _LOW_HRV)),
                           ["hrv_low", "rhr_up", "load_ratio_high"]),
    "no_watch_all_week": (_week(*[(back, {"sleep_hrv": None, "hrv_baseline": None, "rhr": None, "load_ratio": None})
                                  for back in range(7)]), []),
    "no_days_at_all": ([], []),
    # [A5] A day before the 7-day window (a low resting HR) doesn't drag the average down, and an undated one is skipped.
    "days_outside_the_window_are_left_out": (
        _week((0, {"rhr": 60})) + [{"date": (TODAY - timedelta(days=7)).isoformat(), "rhr": 30},
                                   {"date": None, "rhr": 30}], []),
}


@pytest.mark.parametrize("days, signs", SUMMARY_CASES.values(), ids=SUMMARY_CASES)
def test_recovery_is_poor_on_any_one_sign_and_a_missing_value_is_never_a_sign(days, signs):
    summary = summarise_recovery(days, TODAY)

    assert (summary["poor"], summary["signs"], summary["easy_days"]) == (bool(signs), signs, 3)


@pytest.mark.parametrize("workout, eases", [
    ({"session_type": "intervals"}, True), ({"session_type": "fartlek"}, True),
    ({"session_type": "benchmark"}, True), ({"session_type": "long_easy_run"}, True),
    ({"session_type": None, "type": "long"}, True),  # an older row with only its database type
    ({"session_type": "easy_run"}, False), ({"session_type": "walk_run"}, False),
    ({"session_type": "strides"}, False), ({"session_type": "strength"}, False), ({"session_type": "rest"}, False),
])
def test_hard_sessions_benchmarks_and_long_runs_are_what_poor_recovery_eases(workout, eases):
    assert has_session_to_ease([{"session_type": "easy_run"}, workout]) is eases


def test_the_saved_days_read_back_oldest_first_within_the_dates_asked(backend_db):
    database = backend_db[0]
    user_id = new_user(database)
    save_daily_signals(database, user_id, [_day("2026-12-03"), _day("2026-12-01"), _day("2026-11-20")], FIRST_SAVE)

    assert read_daily_signals(database, user_id, date(2026, 11, 27), date(2026, 12, 3)) == [
        _day("2026-12-01"), _day("2026-12-03")], backend_db[1]


def test_a_day_sent_as_compact_digits_is_saved_and_overwritten_under_its_dashed_date(backend_db):
    # One date spelling per day, so a rerun's 2026-12-02 overwrites the 20261202 row instead of adding a second.
    database = backend_db[0]
    user_id = new_user(database)

    save_daily_signals(database, user_id, [_day("20261202")], FIRST_SAVE)
    save_daily_signals(database, user_id, [_day("2026-12-02", rhr=61)], RERUN)

    assert [(row["date"], row["rhr"]) for row in _rows(database)] == [("2026-12-02", 61)], backend_db[1]
