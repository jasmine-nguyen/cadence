"""Post-run feedback: saving a rating against her done run, and the next run shown after a save.

Runs on both back ends (`backend_db`: local SQLite and fake Turso).
"""

from datetime import date, datetime, timezone

from backend import db
from backend.workout_feedback import next_planned_workout, read_recent_feedback, save_feedback
from tests.support.core_rows import feedback_row, new_id, plan_row, user_row, workout_row

FIRST_SAVE = datetime(2026, 11, 25, 9, 0, tzinfo=timezone.utc)
LATER_SAVE = datetime(2026, 11, 26, 9, 0, tzinfo=timezone.utc)
TODAY = date(2026, 11, 25)


def _new_user(database):
    db.apply_migrations(database)
    user_id = new_id()
    database.execute(*user_row(user_id))
    return user_id


def _feedback(database):
    return database.execute("SELECT workout_id, felt, note, created_at FROM feedback")


def test_a_blank_note_is_stored_as_null_and_a_resave_keeps_the_first_saved_time(backend_db):
    # [A5] [A6]
    database = backend_db[0]
    user_id = _new_user(database)
    database.execute(*workout_row(user_id, None, day="2026-11-25", status="done", workout_id="one-off",
                                  coros_activity_id="act-1"))

    # A done one-off (no plan) still takes feedback.
    assert save_feedback(database, user_id, "one-off", "easy", "   \n ", FIRST_SAVE) == "saved"
    assert _feedback(database) == [
        {"workout_id": "one-off", "felt": "easy", "note": None, "created_at": FIRST_SAVE.isoformat()}]

    assert save_feedback(database, user_id, "one-off", "hard", "  calves tight  ", LATER_SAVE) == "saved"
    assert _feedback(database) == [
        {"workout_id": "one-off", "felt": "hard", "note": "calves tight", "created_at": FIRST_SAVE.isoformat()}]


def test_the_next_run_is_the_first_live_planned_run_of_her_active_plan_after_today(backend_db):
    # [A7] [A8]
    database = backend_db[0]
    user_id = _new_user(database)
    active = new_id()
    database.batch([
        plan_row(active, user_id),
        # Today's own planned run is not "next".
        workout_row(user_id, active, day="2026-11-25", title="Today run", planned_duration_s=1200),
        workout_row(user_id, None, day="2026-11-26", title="No plan run", planned_duration_s=1200),
        workout_row(user_id, active, day="2026-11-27", status="replaced", title="Replaced run"),
        workout_row(user_id, active, day="2026-11-27", title="Tempo run", planned_duration_s=1530),
        workout_row(user_id, active, day="2026-11-29", title="Long run", planned_duration_s=3600),
    ])

    # 1530 s is 25.5 min: rounded to a whole number for the card.
    assert next_planned_workout(database, user_id, TODAY) == {
        "date": "2026-11-27", "title": "Tempo run", "minutes": 26}

    # The last planned run: none after it.
    assert next_planned_workout(database, user_id, date(2026, 11, 29)) is None


def test_there_is_no_next_run_when_her_only_plan_is_paused(backend_db):
    # [A9]
    database = backend_db[0]
    user_id = _new_user(database)
    paused = new_id()
    database.batch([
        plan_row(paused, user_id, status="paused", paused_on="2026-11-20"),
        workout_row(user_id, paused, day="2026-11-27", title="Tempo run", planned_duration_s=1500),
    ])

    assert next_planned_workout(database, user_id, TODAY) is None


def test_recent_feedback_leaves_out_another_users_ratings(backend_db):
    # [A10] Only her own ratings reach the nightly coach, even for runs on the same day.
    database = backend_db[0]
    user_id, other_id = _new_user(database), new_id()
    database.batch([
        user_row(other_id),
        workout_row(user_id, None, day="2026-11-24", status="done", workout_id="hers"),
        workout_row(other_id, None, day="2026-11-24", status="done", workout_id="theirs"),
        feedback_row(user_id, "hers", "just_right"),
        feedback_row(other_id, "theirs", "hard", note="Not hers."),
    ])

    assert [row["felt"] for row in read_recent_feedback(database, user_id, "2026-11-18", "2026-11-24")] == [
        "just_right"]
