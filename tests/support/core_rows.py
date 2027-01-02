"""Shared row builders for the core tables (each returns an (sql, params) pair for `execute` / `batch`),
`new_user` (migrate, then save a user with no plan), `seed_user_with_plan` (migrate, then save a user with a plan),
small readers for what tests check after a pause or resume, and `freeze_plan_read` (a stale paused read)."""

import json
import uuid
from datetime import date, datetime, timedelta, timezone

from backend import db, plan_generation_runs
from backend.fingerprints import content_hash
from backend.strength_pushes import push_name
from backend.user_time_zone import utc_stamp
from backend.weekly_split import DEFAULT_STRENGTH_SESSION_MINUTES
from backend.workout_steps import heart_rate_bands

CREATED_AT = "2026-11-19T10:00:00+00:00"
DAY = "2026-11-20"
# For a plan starting Mon 30 Nov 2026: the Monday of its week 2, and 10:00 Melbourne that day (the earliest change
# day is then Tue 8).
WEEK_2_MONDAY = date(2026, 12, 7)
WEEK_2_MONDAY_10AM = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)


def new_id():
    return str(uuid.uuid4())


def user_row(user_id):
    return (
        "INSERT INTO users (id, email, created_at) VALUES (?, ?, ?)",
        (user_id, f"{user_id}@example.test", CREATED_AT),
    )


# The heart-rate values her bands were first built from (`backend/workout_steps.py`), saved on Jas's row.
JAS_HEART_RATE = {"lthr_bpm": 153, "max_hr_bpm": 169}
JAS_BANDS = heart_rate_bands(JAS_HEART_RATE)


def set_heart_rate(database, user_id, heart_rate=JAS_HEART_RATE):
    """Save `heart_rate` ({lthr_bpm, max_hr_bpm}) on the user's row, as the README's runbook does."""
    database.execute("UPDATE users SET lthr_bpm = ?, max_hr_bpm = ? WHERE id = ?",
                     (heart_rate["lthr_bpm"], heart_rate["max_hr_bpm"], user_id))


def set_timezone(database, user_id, zone):
    """Save `zone` (an IANA name, or any text for an unknown one) as the user's `users.timezone`."""
    database.execute("UPDATE users SET timezone = ? WHERE id = ?", (zone, user_id))


def push_tokens(database, user_id):
    """The user's registered phones (push tokens), sorted."""
    return [row["token"] for row in database.execute(
        "SELECT token FROM push_tokens WHERE user_id = ? ORDER BY token", (user_id,))]


def register_push_tokens(database, user_id, *tokens):
    """Register each token as one of the user's phones, as `PUT /me/push-token` does (a token moves accounts)."""
    for token in tokens:
        database.execute("INSERT INTO push_tokens (token, user_id, created_at) VALUES (?, ?, ?)"
                         " ON CONFLICT (token) DO UPDATE SET user_id = excluded.user_id", (token, user_id, CREATED_AT))


def plan_row(plan_id, user_id, status="active", days_per_week=4, start_date="2026-11-16", weeks_total=8, **columns):
    """A plans row. Extra `columns` (e.g. paused_on, target_date) are only written when given:
    some tests insert before later migrations add them."""
    columns = {
        "id": plan_id,
        "user_id": user_id,
        "goal_type": "5k",
        "days_per_week": days_per_week,
        "status": status,
        "start_date": start_date,
        "weeks_total": weeks_total,
        "created_at": CREATED_AT,
        **columns,
    }
    return (
        f"INSERT INTO plans ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
        tuple(columns.values()),
    )


def new_user(database):
    """Migrate, then save one user with no plan. Returns the user_id."""
    db.apply_migrations(database)
    user_id = new_id()
    database.execute(*user_row(user_id))
    return user_id


def seed_user_with_plan(database, *workouts, **plan_overrides):
    """Migrate, then save one user with a plan (active, 4 run days, starts 2026-11-16, 8 weeks unless overridden)
    and a `workout_row` for each workout's kwargs (`plan_id=None` makes it a one-off). Returns (user_id, plan_id)."""
    db.apply_migrations(database)
    user_id, plan_id = new_id(), new_id()
    database.batch([
        user_row(user_id),
        plan_row(plan_id, user_id, **plan_overrides),
        *[workout_row(user_id, w.pop("plan_id", plan_id), **w) for w in workouts],
    ])
    return user_id, plan_id


def plan_week_row(plan_id, week, title=None, phase=None, deload=0, focus=None):
    return (
        "INSERT INTO plan_weeks (plan_id, week, title, phase, deload, focus) VALUES (?, ?, ?, ?, ?, ?)",
        (plan_id, week, title, phase, deload, focus),
    )


def workout_row(
    user_id,
    plan_id,
    day=DAY,
    status="planned",
    adjustment_id=None,
    coros_activity_id=None,
    workout_id=None,
    title="Easy run",
    steps_json=None,
    planned_duration_seconds=None,
    coros_name=None,
    type="run",
    **actuals,
):
    """A workouts row (a run unless `type` says otherwise). `actuals` (e.g. actual_duration_seconds, session_type) are
    only written when given."""
    columns = {
        "id": workout_id or new_id(),
        "user_id": user_id,
        "plan_id": plan_id,
        "adjustment_id": adjustment_id,
        "scheduled_date": day,
        "type": type,
        "title": title,
        "steps_json": steps_json,
        "planned_duration_seconds": planned_duration_seconds,
        "coros_name": coros_name,
        "status": status,
        "coros_activity_id": coros_activity_id,
        "created_at": CREATED_AT,
        **actuals,
    }
    return (
        f"INSERT INTO workouts ({', '.join(columns)}) VALUES ({', '.join('?' for _ in columns)})",
        tuple(columns.values()),
    )


def watch_walk_row(user_id, day=DAY, **actuals):
    """A walk or hike the nightly check saved from the watch: a completed one-off of type `walk` (never a planned
    walk-run, which is a `run` with session type `walk_run`). `actuals` as `workout_row` (e.g. actual_distance_km)."""
    return workout_row(user_id, None, day=day, status="completed", type="walk", title="Walking",
                       coros_activity_id=actuals.pop("coros_activity_id", new_id()), **actuals)


def finished_easy_run(today, days_ago, run_min_per_km, minutes=30, session_type="easy_run", status="completed"):
    """A `workout_row`'s kwargs for a run of `minutes`, planned as 30 (20 of them running), `days_ago` before `today`:
    the run at `run_min_per_km`, its two 5-min walks at 15 min a km."""
    walk = {"name": "Easy walk", "duration_minutes": 5}
    return {
        "day": (today - timedelta(days=days_ago)).isoformat(), "session_type": session_type, "status": status,
        "steps_json": json.dumps([walk, {"name": "Easy run", "duration_minutes": 20}, walk]),
        "planned_duration_seconds": 1800, "actual_duration_seconds": minutes * 60,
        "actual_distance_km": 20 / run_min_per_km + 10 / 15,
    }


def strength_workout_row(user_id, plan_id, day=DAY, focus="legs", title="Legs and glutes", steps_json=None,
                         status="planned", strength_id=None, session_minutes=DEFAULT_STRENGTH_SESSION_MINUTES,
                         **columns):
    """A strength day: a workouts row of type `strength` with `focus` as its session type (`steps_json`: the GM2
    workout in speediance-cli's plan format, or None, written for `session_minutes`). `columns` as `workout_row` (e.g. skip_reason)."""
    return workout_row(user_id, plan_id, day=day, status=status, workout_id=strength_id, title=title,
                       steps_json=steps_json, planned_duration_seconds=session_minutes * 60, type="strength",
                       session_type=focus, why_today="Keeps her legs strong for running.", **columns)


def strength_set_row(user_id, workout_id, day, exercise_index, set_index, exercise_id, name, reps, weight,
                     target_reps=10, volume=0):
    """One saved GM2 set (`strength_sets`) of a strength day, as the nightly results step saves it; `reps` None = not
    counted, `weight` and `volume` in Speediance's own unit."""
    return ("INSERT INTO strength_sets (workout_id, user_id, scheduled_date, exercise_index, set_index, exercise_id,"
            " exercise_name, target_reps, reps_done, weight_raw, volume_raw) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (workout_id, user_id, day, exercise_index, set_index, exercise_id, name, target_reps, reps, weight, volume))


def paired_sends(database, user_id, columns):
    """Her sends as tuples of `columns`, by version, checked to be the same in `strength_pushes` and
    `strength_push_history` (the nightly push writes both together)."""
    pushes, history = ([tuple(row[column] for column in columns) for row in database.execute(
        f"SELECT {', '.join(columns)} FROM {table} WHERE user_id = ? ORDER BY version", (user_id,))]
        for table in ("strength_pushes", "strength_push_history"))
    assert pushes == history
    return pushes


def legs_push_name(day, version=1):
    """The GM2 name the nightly push gives a leg day's `version` sent for `day` (ISO)."""
    return push_name(date.fromisoformat(day), "legs", version)


def strength_push_rows(user_id, workout_id, day, status="sent", version=1):
    """The day's workout (`version`, named ` · vN` from 2) sent to the GM2 the evening before, as the nightly push
    records it: a (strength_pushes row, its strength_push_history copy with the same id)."""
    name = legs_push_name(day, version)
    push_id, created_at = new_id(), f"{day}T00:00:00+00:00"
    return (
        ("INSERT INTO strength_pushes (id, user_id, workout_id, scheduled_date, name, plan_hash, version,"
         " status, created_at) VALUES (?, ?, ?, ?, ?, 'hash', ?, ?, ?)",
         (push_id, user_id, workout_id, day, name, version, status, created_at)),
        ("INSERT INTO strength_push_history (id, user_id, scheduled_date, name, plan_hash, version, status,"
         " created_at) VALUES (?, ?, ?, ?, 'hash', ?, ?, ?)",
         (push_id, user_id, day, name, version, status, created_at)),
    )


SAVED_LEGS = '{"name": "legs saved", "exercises": []}'  # a light leg workout (no sets), so new leg days may copy it


def saved_strength_workout_rows(user_id, plan_id, upper_core=True, workout=None):
    """Strength days holding saved GM2 workouts on a plan from Mon 30 Nov: a done leg day (Sun 6 Dec, workout
    `SAVED_LEGS`) and, with `upper_core`, an older (Tue 1) and a newer (Sat 5) done upper/core day ("upper older",
    "upper newer"); plus a replaced upper/core day on the latest date (Sun 13, "upper replaced"), never reused.
    `workout` (a steps_json string) replaces every one of those labels, for replies that read the exercises."""
    upper_title = "Upper body & core strength"
    upper = [("2026-12-01", "upper older"), ("2026-12-05", "upper newer")] if upper_core else []
    return [
        strength_workout_row(user_id, plan_id, day="2026-12-06", steps_json=workout or SAVED_LEGS, status="completed"),
        *[strength_workout_row(user_id, plan_id, day=day, focus="upper_core", title=upper_title,
                               steps_json=workout or label, status="completed") for day, label in upper],
        strength_workout_row(user_id, plan_id, day="2026-12-13", focus="upper_core", title=upper_title,
                             steps_json=workout or "upper replaced", status="replaced"),
    ]


def check_in_row(user_id, plan_id, stamp, status):
    """A check_ins row with `status`, for 2 runs missed through 23 Nov 2026, stamped `stamp` (UTC ISO text)."""
    return (
        "INSERT INTO check_ins (id, user_id, plan_id, status, reason, missed_through, missed_count, created_at,"
        " updated_at) VALUES (?, ?, ?, ?, 'busy', '2026-11-23', 2, ?, ?)",
        (new_id(), user_id, plan_id, status, stamp, stamp),
    )


def running_check_in_row(user_id, plan_id, created_at):
    """A check_ins row still running (a check-in re-plan in progress), started at `created_at` (a datetime)."""
    return check_in_row(user_id, plan_id, utc_stamp(created_at), "running")


def busy_plan_refusals(database, user_id, plan_id, now):
    """The refusals every app change to her plan shares, in order, as (code, set_up): a plan build running; then
    (that build done) a check-in running; then (that ended) a pace change running; then the plan paused. Call each
    set_up just before its try."""
    builds = []
    return [
        ("plan_building", lambda: builds.append(plan_generation_runs.start_run(database, user_id, {}, now,
                                                                               limits_exempt=True))),
        ("check_in_running", lambda: (plan_generation_runs.finish_run(database, builds[0], "done", now),
                                      database.execute(*running_check_in_row(user_id, plan_id, now)))),
        ("pace_change_running", lambda: (database.execute("UPDATE check_ins SET status = 'done' WHERE user_id = ?",
                                                          (user_id,)),
                                         save_pace_change(database, user_id, plan_id, now))),
        ("no_active_plan", lambda: database.execute("UPDATE plans SET status = 'paused' WHERE id = ?", (plan_id,))),
    ]


def feedback_row(user_id, workout_id, felt, note=None, hurts_at=None):
    return (
        "INSERT INTO feedback (id, user_id, workout_id, felt, note, created_at, hurts_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (new_id(), user_id, workout_id, felt, note, CREATED_AT, hurts_at),
    )


def pause_state(database, plan_id):
    """The plan's (status, paused_on, paused_until)."""
    [row] = database.execute("SELECT status, paused_on, paused_until FROM plans WHERE id = ?", (plan_id,))
    return row["status"], row["paused_on"], row["paused_until"]


def freeze_plan_read(database, monkeypatch, plan_id):
    """Make `resume_plan` read the plan as it is now, as a caller that read it before a racing resume would."""
    from backend import plan_pause

    [row] = database.execute(
        f"SELECT {plan_pause.PLAN_COLUMNS} FROM plans WHERE id = ?", (plan_id,))
    monkeypatch.setattr(plan_pause, "_plan", lambda database, user_id, status: dict(row))


def planned_dates(database, plan_id):
    """The plan's planned run dates, earliest first."""
    rows = database.execute(
        "SELECT scheduled_date FROM workouts WHERE plan_id = ? AND status = 'planned' ORDER BY scheduled_date", (plan_id,)
    )
    return [row["scheduled_date"] for row in rows]


def adjustment_row(adjustment_id, user_id, plan_id, source="app_edit", kind="reschedule", used_ai=0,
                   created_at=CREATED_AT, reason="Moved to rest after a short night."):
    """One adjustment's insert for `database.batch` (an app move by default)."""
    return (
        "INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (adjustment_id, user_id, plan_id, source, kind, reason, used_ai, created_at),
    )


def save_adjustment(database, user_id, plan_id, source, created_at):
    """Save one `missed` adjustment from `source` ('nightly' or 'check_in'), stamped `created_at` (a datetime) in
    UTC ISO text like the code's rows."""
    database.execute(
        "INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
        " VALUES (?, ?, ?, ?, 'missed', 'x', 1, ?)",
        (new_id(), user_id, plan_id, source, created_at.astimezone(timezone.utc).isoformat(timespec="seconds")))


def save_pace_change(database, user_id, plan_id, created_at, status="running"):
    """Save a pace change's change as its batch does: an AI 'app_edit' adjustment linked from a `pace_changes` row
    (still `status` until its worker finishes), both stamped `created_at` (a datetime) in UTC ISO text."""
    adjustment_id, stamp = new_id(), utc_stamp(created_at)
    database.batch([
        ("INSERT INTO adjustments (id, user_id, plan_id, source, kind, reason, used_ai, created_at)"
         " VALUES (?, ?, ?, 'app_edit', 'reschedule', 'Pace changed', 1, ?)", (adjustment_id, user_id, plan_id, stamp)),
        pace_change_row(user_id, plan_id, adjustment_id, stamp, status),
    ])


def pace_change_row(user_id, plan_id, adjustment_id, stamp, status):
    """A `pace_changes` row to the habit pace with `status`, linked to `adjustment_id`, stamped `stamp` (UTC ISO)."""
    return ("INSERT INTO pace_changes (id, user_id, plan_id, status, progression, adjustment_id, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, 'habit', ?, ?, ?)",
            (new_id(), user_id, plan_id, status, adjustment_id, stamp, stamp))


def watch_entry_row(user_id, day, coros_name, steps_json):
    """A `watch_entries` record: the watch's `coros_name` entry on `day` holds these steps, so a sync keeps it."""
    return (
        "INSERT INTO watch_entries (user_id, scheduled_date, coros_name, steps_hash) VALUES (?, ?, ?, ?)",
        (user_id, day, coros_name, content_hash(json.loads(steps_json))),
    )
