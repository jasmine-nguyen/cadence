from datetime import date, datetime, timezone

from backend.running_shoes import replace_shoe, shoe_km
from tests.support.core_rows import new_user, workout_row

NOW = datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc)


def test_shoe_km_adds_only_done_runs_from_its_first_day_to_the_starting_km_rounded_to_one_decimal(backend_db):
    # [A1] [A2]
    database = backend_db[0]
    user_id = new_user(database)
    shoe = replace_shoe(database, user_id, "Cloudsurfer", 0.1, date(2026, 12, 3), NOW)
    database.batch([
        workout_row(user_id, None, day="2026-12-03", status="done", actual_distance_km=0.2),
        *[
            workout_row(user_id, None, day="2026-12-04", status=status, actual_distance_km=7.0)
            for status in ("planned", "skipped", "missed", "replaced")
        ],
    ])
    # 0.1 + 0.2 is 0.30000000000000004 in floats: the reply reads 0.3.
    assert shoe_km(database, user_id, shoe) == 0.3


def test_replace_shoe_with_no_current_pair_starts_one_from_today_and_retires_nothing(backend_db):
    database = backend_db[0]
    user_id = new_user(database)
    shoe = replace_shoe(database, user_id, "Pegasus", 12.5, date(2026, 12, 3), NOW)
    assert {k: shoe[k] for k in ("name", "start_date", "starting_km")} == {
        "name": "Pegasus", "start_date": "2026-12-03", "starting_km": 12.5,
    }
    rows = database.execute("SELECT retired_on FROM shoes WHERE user_id = ?", (user_id,))
    assert rows == [{"retired_on": None}]


def test_shoe_km_rounds_the_total_to_one_decimal(backend_db):
    database = backend_db[0]
    user_id = new_user(database)
    shoe = replace_shoe(database, user_id, "Pegasus", 10.04, date(2026, 12, 3), NOW)
    database.batch([workout_row(user_id, None, day="2026-12-03", status="done", actual_distance_km=2.33)])
    assert shoe_km(database, user_id, shoe) == 12.4  # 12.37
