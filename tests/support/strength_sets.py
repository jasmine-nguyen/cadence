"""Saved GM2 results for tests: `strength_sets` rows as the nightly check writes them (`backend/strength_results.py`)."""

from tests.support.core_rows import new_id, strength_set_row, strength_workout_row


def save_sets(database, user_id, workout_id, day, rows):
    """Saves one strength day's sets. Each row is (exercise_index, set_index, exercise_id, exercise_name,
    target_reps, reps_done, weight_raw, volume_raw), in Speediance's own unit; reps_done None = not counted."""
    database.batch([
        strength_set_row(user_id, workout_id, day, exercise_index, set_index, exercise_id, name, reps, weight,
                         target_reps=target_reps, volume=volume)
        for exercise_index, set_index, exercise_id, name, target_reps, reps, weight, volume in rows])


def squat_sets(reps=10, done=10, weight=8):
    """3 sets of the shortlist's squat for `save_sets`: `done` of `reps` reps at `weight`."""
    return [(1, index, 202, "Barbell Back Squat", reps, done, weight, done * weight) for index in range(3)]


def save_session(database, user_id, plan_id, day, rows, volume_raw=None):
    """A done strength day on `day` with these `save_sets` rows and its total volume; returns the day's id."""
    workout_id = new_id()
    database.batch([strength_workout_row(user_id, plan_id, day=day, strength_id=workout_id, status="completed",
                                         strength_volume_raw=volume_raw)])
    save_sets(database, user_id, workout_id, day, rows)
    return workout_id
