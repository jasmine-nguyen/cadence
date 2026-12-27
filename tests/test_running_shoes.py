from datetime import date, datetime, timezone

from backend.running_shoes import replace_shoe, shoe_km
from tests.support.core_rows import new_user, watch_walk_row, workout_row

NOW = datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc)


def test_shoe_km_adds_only_done_runs_from_its_first_day_to_the_starting_km_rounded_to_one_decimal(backend_db):
    # [A1] [A2]
    database = backend_db[0]
    user_id = new_user(database)
    shoe = replace_shoe(database, user_id, "Cloudsurfer", 0.1, date(2026, 12, 3), NOW)
    database.batch([
        workout_row(user_id, None, day="2026-12-03", status="completed", actual_distance_km=0.2),
        watch_walk_row(user_id, day="2026-12-04", actual_distance_km=5.0),  # walks don't wear running shoes
        *[
            workout_row(user_id, None, day="2026-12-04", status=status, actual_distance_km=7.0)
            for status in ("planned", "skipped", "missed", "replaced")
        ],
    ])
    # 0.1 + 0.2 is 0.30000000000000004 in floats: the reply reads 0.3.
    assert shoe_km(database, user_id, shoe) == 0.3


def test_shoe_km_rounds_the_total_to_one_decimal(backend_db):
    database = backend_db[0]
    user_id = new_user(database)
    shoe = replace_shoe(database, user_id, "Pegasus", 10.04, date(2026, 12, 3), NOW)
    database.batch([workout_row(user_id, None, day="2026-12-03", status="completed", actual_distance_km=2.33)])
    assert shoe_km(database, user_id, shoe) == 12.4  # 12.37
