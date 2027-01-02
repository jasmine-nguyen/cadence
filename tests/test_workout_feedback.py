"""Post-run feedback: saving a rating against her done run, and the next run shown after a save."""

from datetime import date, datetime, timedelta, timezone

from backend.workout_feedback import next_planned_workout, read_pain_ease_until, read_recent_feedback, save_feedback
from tests.support.core_rows import feedback_row, new_id, new_user, plan_row, user_row, watch_walk_row, workout_row
from tests.support.core_rows import seed_user_with_plan, strength_workout_row

FIRST_SAVE = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)
LATER_SAVE = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)
TODAY = date(2026, 11, 25)


def _feedback(database):
    return database.execute("SELECT f.workout_id, w.effort_rating, f.felt, f.note, f.created_at FROM feedback f"
                            " JOIN workouts w ON w.id = f.workout_id")


def test_a_blank_note_is_stored_as_null_and_a_resave_keeps_the_first_saved_time(backend_db):
    # [A5] [A6]
    database = backend_db[0]
    user_id, plan_id = seed_user_with_plan(database)
    database.execute(*workout_row(user_id, None, day="2026-11-25", status="completed", workout_id="one-off",
                                  coros_activity_id="act-1"))

    database.execute(*watch_walk_row(user_id, day="2026-11-25", workout_id="walk"))
    database.execute(*strength_workout_row(user_id, plan_id, day="2026-11-25", status="completed", strength_id="gym"))

    # A done one-off (no plan) still takes feedback; a walk from the watch or a done strength day reads as no such
    # workout.
    assert save_feedback(database, user_id, "walk", "light", None, FIRST_SAVE) == ("not_found", None)
    assert save_feedback(database, user_id, "gym", "light", None, FIRST_SAVE) == ("not_found", None)
    assert save_feedback(database, user_id, "one-off", "light", "   \n ", FIRST_SAVE) == ("saved", "light")
    assert _feedback(database) == [{"workout_id": "one-off", "effort_rating": "light", "felt": "easy", "note": None,
                                    "created_at": FIRST_SAVE.isoformat()}]

    assert save_feedback(database, user_id, "one-off", "max_effort", "  calves tight  ", LATER_SAVE) == ("saved", "max_effort")
    assert _feedback(database) == [{"workout_id": "one-off", "effort_rating": "max_effort", "felt": "hard",
                                    "note": "calves tight", "created_at": FIRST_SAVE.isoformat()}]


def test_the_next_run_is_the_first_live_planned_run_of_her_active_plan_after_today(backend_db):
    # [A7] [A8]
    database = backend_db[0]
    user_id = new_user(database)
    active = new_id()
    database.batch([
        plan_row(active, user_id),
        # Today's own planned run is not "next".
        workout_row(user_id, active, day="2026-11-25", title="Today run", planned_duration_seconds=1200),
        workout_row(user_id, None, day="2026-11-26", title="No plan run", planned_duration_seconds=1200),
        workout_row(user_id, active, day="2026-11-27", status="replaced", title="Replaced run"),
        workout_row(user_id, active, day="2026-11-27", title="Tempo run", planned_duration_seconds=1530),
        workout_row(user_id, active, day="2026-11-29", title="Long run", planned_duration_seconds=3600),
    ])

    # 1530 s is 25.5 min: rounded to a whole number for the card.
    assert next_planned_workout(database, user_id, TODAY) == {
        "date": "2026-11-27", "title": "Tempo run", "minutes": 26}

    # The last planned run: none after it.
    assert next_planned_workout(database, user_id, date(2026, 11, 29)) is None


def test_recent_feedback_leaves_out_another_users_ratings(backend_db):
    # [A10] Only her own ratings reach the nightly coach, even for runs on the same day.
    database = backend_db[0]
    user_id, other_id = new_user(database), new_id()
    database.batch([
        user_row(other_id),
        workout_row(user_id, None, day="2026-11-24", status="completed", workout_id="hers"),
        workout_row(other_id, None, day="2026-11-24", status="completed", workout_id="theirs"),
        feedback_row(user_id, "hers", "just_right"),
        feedback_row(other_id, "theirs", "hard", note="Not hers."),
        # Rated on the watch only (no feedback row): listed too. A done run with no rating at all isn't.
        workout_row(user_id, None, day="2026-11-23", status="completed", workout_id="watch-rated", effort_rating="hard"),
        workout_row(user_id, None, day="2026-11-22", status="completed", workout_id="unrated"),
    ])

    rows = read_recent_feedback(database, user_id, "2026-11-18", "2026-11-24")
    assert [(row["effort_rating"], row["note"], row["hurts_at"]) for row in rows] == [
        ("hard", None, None), ("moderate", None, None)]


def test_her_app_save_changes_a_watch_rating_and_an_older_apps_same_nearest_rating_keeps_it(backend_db):
    # A watch-imported rating (no feedback row yet) behaves like her own: an old app's "hard" keeps Max Effort, and
    # a new rating overwrites it.
    database = backend_db[0]
    user_id = new_user(database)
    database.execute(*workout_row(user_id, None, day="2026-11-25", status="completed", workout_id="run",
                                  effort_rating="max_effort"))

    assert save_feedback(database, user_id, "run", "hard", None, FIRST_SAVE, from_old_app=True) == (
        "saved", "max_effort")
    assert [(row["effort_rating"], row["felt"]) for row in _feedback(database)] == [("max_effort", "hard")]
    assert save_feedback(database, user_id, "run", "light", "fine", LATER_SAVE) == ("saved", "light")
    assert [(row["effort_rating"], row["felt"]) for row in _feedback(database)] == [("light", "easy")]


def test_something_hurts_eases_3_days_from_the_report_not_the_run_until_she_clears_it(backend_db):
    database = backend_db[0]
    user_id, other_id = new_user(database), new_id()
    database.batch([
        user_row(other_id),
        workout_row(user_id, None, day="2026-11-20", status="completed", workout_id="hers"),
        workout_row(other_id, None, day="2026-11-20", status="completed", workout_id="theirs"),
        feedback_row(other_id, "theirs", "hard", hurts_at="2026-12-20T00:00:00+00:00"),
    ])
    # 21:59 and 22:00 on Wed 25 Nov in Melbourne: from 22:00 tonight's check has run, so the days start a day later.
    at_ten = datetime(2026, 11, 25, 11, 0, tzinfo=timezone.utc)
    before_ten = at_ten - timedelta(minutes=1)
    assert read_pain_ease_until(database, user_id) is None

    for now, hurts, until in (
        (before_ten, True, date(2026, 11, 28)),
        (at_ten, True, date(2026, 11, 29)),  # said again: from the later report
        (at_ten, None, date(2026, 11, 29)),  # a save that doesn't mention it keeps it
        (at_ten, False, None),
    ):
        assert save_feedback(database, user_id, "hers", "light", None, now, hurts) == ("saved", "light")
        assert read_pain_ease_until(database, user_id) == until, (now, hurts)
