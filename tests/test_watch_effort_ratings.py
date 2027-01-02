"""Saving the COROS watch's effort rating on done runs (`backend/watch_effort_ratings.py`).

Seam: `save_watch_ratings(database, coros, user_id, today, ...)`: what it writes to `workouts.effort_rating`, what
it leaves alone, and that its lines hold counts only. Only the system boundaries are faked: coros-mcp (the shared
in-memory COROS, behind a real `CorosSession`) and Turso (`backend_db`). Dates and activities are made up.
"""

from datetime import datetime, timezone

from backend.coros_client import CorosSession
from backend.workout_feedback import EFFORT_RATINGS
from tests.support.account_logins import SECRET_WITH_OLD_LOGINS, store_logins_from
from tests.support.core_rows import feedback_row, seed_user_with_plan
from tests.support.fake_coros_api import RUN_LAP_DETAIL, FakeCorosCalendar, melbourne_day, melbourne_today

CREDS = SECRET_WITH_OLD_LOGINS
HURT_AT = "2026-12-20T00:00:00+00:00"


def _detail(feel_type):
    """An activity detail reply whose watch rating is `feel_type` (None: no `sportFeelInfo` at all)."""
    if feel_type is None:
        return dict(RUN_LAP_DETAIL)
    return {**RUN_LAP_DETAIL, "sportFeelInfo": {"feelType": feel_type}}


def _ratings(database, user_id):
    rows = database.execute("SELECT id, effort_rating FROM workouts WHERE user_id = ?", (user_id,))
    return {row["id"]: row["effort_rating"] for row in rows}


def test_empty_ratings_of_recent_done_runs_are_filled_from_the_watch_and_nothing_else_changes(
    backend_db, monkeypatch
):
    database, backend_name, _, _ = backend_db

    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    # (workout id, days ago, watch feelType or None for no rating info, row extras)
    # One plan run a day; the other cases are one-offs (added or unplanned runs), which can share a day.
    one_off = dict(plan_id=None, title="Run")
    cases = [
        ("planned", -1, 1, {}),
        ("added", 0, 5, dict(plan_id=None, title="Added run")),
        ("unplanned", -2, 3, one_off),
        ("app-rated", 0, 4, dict(effort_rating="light")),
        ("not-rated", -1, 0, one_off),
        ("no-feel-info", -1, None, one_off),
        ("unknown-number", -1, 6, one_off),
        ("too-old", -3, 4, {}),
        ("watch-walk", -1, 2, dict(plan_id=None, type="walk", title="Walk")),
        ("read-fails", -2, None, {}),
    ]
    workouts = []
    for workout_id, offset, feel_type, extras in cases:
        coros.add_activity(offset, activity_id=workout_id, hour=7)
        coros.activity_details[workout_id] = _detail(feel_type)
        workouts.append(dict(workout_id=workout_id, day=melbourne_day(offset), status="completed",
                             coros_activity_id=workout_id, **extras))
    coros.activity_details["read-fails"] = RuntimeError(f"detail broke for {CREDS['COROS_PASSWORD']}")
    user_id, _ = seed_user_with_plan(database, *workouts)
    database.batch([feedback_row(user_id, "app-rated", "easy", note="Legs tired", hurts_at=HURT_AT)])

    from backend.watch_effort_ratings import save_watch_ratings

    expected = {
        "planned": "very_light",
        "added": "max_effort",
        "unplanned": "moderate",
        "app-rated": "light",  # her own rating is never overwritten
        "not-rated": None,
        "no-feel-info": None,
        "unknown-number": None,
        "too-old": None,  # outside the look-back
        "watch-walk": None,  # walks get no rating
        "read-fails": None,  # counted, never raised
    }

    lines = save_watch_ratings(database, CorosSession(CREDS), user_id, melbourne_today())
    assert _ratings(database, user_id) == expected, backend_name
    [kept] = database.execute("SELECT note, hurts_at FROM feedback WHERE workout_id = 'app-rated'")
    assert kept == {"note": "Legs tired", "hurts_at": HURT_AT}
    assert database.execute("SELECT workout_id FROM feedback") == [{"workout_id": "app-rated"}]

    # A rerun is safe: nothing new is written.
    rerun = save_watch_ratings(database, CorosSession(CREDS), user_id, melbourne_today())
    assert _ratings(database, user_id) == expected

    printed = "\n".join(lines + rerun)
    assert printed and all(line.startswith("watch ratings") for line in lines + rerun)
    for rating in EFFORT_RATINGS:
        assert rating not in printed
    assert "feelType" not in printed
    assert CREDS["COROS_PASSWORD"] not in printed and "detail broke" not in printed
    for workout_id, *_ in cases:
        assert workout_id not in printed


def test_the_by_hand_check_prints_each_done_runs_raw_watch_number_and_never_a_rating_or_a_save(
    backend_db, monkeypatch, capsys
):
    database = backend_db[0]
    from backend import watch_effort_ratings

    coros = FakeCorosCalendar()
    coros.add_activity(-1, activity_id="rated", hour=7)
    coros.add_activity(-1, activity_id="unrated", hour=17)
    coros.activity_details["rated"] = _detail(4)
    coros.install(monkeypatch)
    day = melbourne_day(-1)
    user_id, _ = seed_user_with_plan(
        database,
        dict(workout_id="rated", day=day, status="completed", coros_activity_id="rated", title="Easy run",
             actual_duration_seconds=1830),
        dict(workout_id="unrated", day=day, status="completed", coros_activity_id="unrated", plan_id=None,
             title="Run", actual_duration_seconds=1200),
    )
    monkeypatch.setattr(watch_effort_ratings, "connect", lambda secrets: database)
    monkeypatch.setattr(watch_effort_ratings, "get_secrets", lambda: dict(CREDS))
    store_logins_from(database, CREDS)

    watch_effort_ratings.main(["--check", "--date", day, "--user-id", user_id])

    out = capsys.readouterr().out
    assert f"{day} Easy run 30 min: feelType 4" in out.splitlines()
    assert f"{day} Run 20 min: feelType none" in out.splitlines()
    assert all(rating not in out for rating in EFFORT_RATINGS)
    assert _ratings(database, user_id) == {"rated": None, "unrated": None}  # read-only


def test_a_rating_she_saves_in_the_app_while_the_watch_is_read_wins(
    backend_db, monkeypatch
):
    # [A4] The save fills an empty rating only, checked at the write: her app rating landing mid-read is kept.
    database, backend_name, _, _ = backend_db
    from backend.watch_effort_ratings import save_watch_ratings
    from backend.workout_feedback import save_feedback

    coros = FakeCorosCalendar()
    coros.install(monkeypatch)
    coros.add_activity(0, activity_id="hers", hour=7)
    coros.activity_details["hers"] = _detail(5)
    user_id, _ = seed_user_with_plan(database, dict(workout_id="hers", day=melbourne_day(0), status="completed",
                                                    coros_activity_id="hers"))
    session = CorosSession(CREDS)
    real_read = session.read_activity_feel_type

    def read_while_she_rates(activity_id, sport_type):
        save_feedback(database, user_id, "hers", "light", None, datetime(2026, 12, 20, 10, tzinfo=timezone.utc))
        return real_read(activity_id, sport_type)

    monkeypatch.setattr(session, "read_activity_feel_type", read_while_she_rates)
    save_watch_ratings(database, session, user_id, melbourne_today())

    assert _ratings(database, user_id) == {"hers": "light"}, backend_name
