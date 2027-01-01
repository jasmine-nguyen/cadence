"""Her strength achievements, found in her saved GM2 results (`strength_sets`) and strength days by the nightly check
after the night's results are saved, and saved once each in `strength_achievements`. Plain code, no Claude.

- best: a session's best set (`strength_results.best_set`) beats every session of the same exercise she had already
  done (saved before tonight, whatever its date, or tonight and earlier), at a weight above 0. A first time doing an exercise is never a best.
- gain: a session's best weight is 50% (then 100%) above her first week's on that exercise, once that week is at
  least 14 days older than the session.
- sessions: her done strength days reach 1, 5, 10, 25, 50 or 100 (hand-marked days count too).
- streak: every strength day done in each of her last weeks with one, 4 weeks in a row (then 8, 12, …).

Best and gain come only from the sessions the night saved (`workout_ids`), so the results backfill never earns one.
Every row is saved `quiet`: nothing here sends or shows it. Ranked rarest first (`rank`).

Health data: never print or log the weights, reps or exercise names. The app server may import this module later:
keep it free of COROS and Claude imports.
"""

import uuid
from collections import defaultdict
from datetime import date, timedelta

from backend.db import Database
from backend.strength_results import best_set, read_exercise_sets

MILESTONES = (1, 5, 10, 25, 50, 100)
GAIN_STEPS = (50, 100)  # percent over her first week's best weight
FIRST_WEEK_DAYS = 7  # her first week on an exercise, from her first session of it
GAIN_BASELINE_AGE_DAYS = 14  # a gain needs a first week at least this much older than the session
STREAK_WEEKS = 4  # a streak row at every multiple of this
# Rarest first: sessions 1000 + N > streak 900 + weeks > gain 500 + % > best (its % jump, under 500).
RANKS = {"sessions": 1000, "streak": 900, "gain": 500, "best_cap": 499}
NEW_STATE = "quiet"  # CAD-187 makes new finds pending (with a one-day expiry)


def _row(kind, key, achieved_on, rank, workout_id=None, exercise_id=None, exercise_name=None, weight_raw=None,
         reps=None, baseline_weight_raw=None, count=None) -> dict:
    return {"kind": kind, "achievement_key": key, "workout_id": workout_id, "achieved_on": achieved_on,
            "exercise_id": exercise_id, "exercise_name": exercise_name, "weight_raw": weight_raw, "reps": reps,
            "baseline_weight_raw": baseline_weight_raw, "count": count, "rank": rank}


def _jump(new: float, old: float) -> float:
    """The best's rank: how far over the old value, in percent, below a gain's."""
    return RANKS["best_cap"] if old <= 0 else min(RANKS["best_cap"], (new - old) / old * 100)


def _set_finds(sets: list[dict], new_ids) -> list[dict]:
    sessions: dict[tuple, list[dict]] = defaultdict(list)  # (exercise id, date, workout id) → its sets
    for row in sets:
        sessions[(row["exercise_id"], row["scheduled_date"], row["workout_id"])].append(row)
    found = []
    # shortcut: each new session scans all her sessions of the exercise; index by exercise if it ever grows large
    for (exercise_id, day, workout_id), rows in sorted(sessions.items(), key=lambda item: item[0][1:]):
        if workout_id not in new_ids or (this := best_set(rows)) is None or this[0] <= 0:
            continue
        # What she had already done: every session saved before tonight (a late-saved one can be older than them),
        # and tonight's other sessions dated before this one.
        earlier = [r for (e, d, w), group in sessions.items()
                   if e == exercise_id and w != workout_id and (w not in new_ids or d < day) for r in group]
        prior = best_set(earlier)
        name = rows[0]["exercise_name"]
        done_before = any(r["scheduled_date"] < day and r["reps_done"] for r in earlier)  # else her first time
        if prior is not None and done_before and this > prior:
            rank = _jump(this[0], prior[0]) if this[0] > prior[0] else _jump(this[1], prior[1])
            found.append(_row("best", f"best:{exercise_id}:{workout_id}", day, rank, workout_id, exercise_id, name,
                              this[0], this[1]))
        counted = [(r["scheduled_date"], r) for r in earlier if r["reps_done"]]
        if not counted:
            continue
        first = date.fromisoformat(min(d for d, _ in counted))
        if (date.fromisoformat(day) - first).days < GAIN_BASELINE_AGE_DAYS:
            continue
        week_end = (first + timedelta(days=FIRST_WEEK_DAYS)).isoformat()
        baseline = best_set([r for d, r in counted if d < week_end])
        if baseline is None or baseline[0] <= 0:
            continue
        percent = (this[0] - baseline[0]) / baseline[0] * 100
        found += [_row("gain", f"gain:{exercise_id}:{step}", day, RANKS["gain"] + step, workout_id, exercise_id, name,
                       this[0], baseline_weight_raw=baseline[0]) for step in GAIN_STEPS if percent >= step]
    return found


def _session_finds(strength_days: list[dict]) -> list[dict]:
    done = sorted((d for d in strength_days if d["status"] == "completed"), key=lambda d: (d["scheduled_date"], d["id"]))
    return [_row("sessions", f"sessions:{n}", day["scheduled_date"], RANKS["sessions"] + n, day["id"], count=n)
            for n, day in enumerate(done, start=1) if n in MILESTONES]


def _week_done(days: list[dict]) -> bool:
    """Every strength day of the week done; a skipped one counts when the night moved it and its copy was done."""
    if any(d["status"] == "planned" for d in days):
        return False
    let_go = sum(d["status"] in ("skipped", "missed") for d in days)
    return let_go <= sum(d["status"] == "completed" and d["moved"] for d in days)


def _streak_finds(strength_days: list[dict], today: date) -> list[dict]:
    weeks: dict[date, list[dict]] = defaultdict(list)  # Monday → that week's strength days
    for day in strength_days:
        when = date.fromisoformat(day["scheduled_date"])
        weeks[when - timedelta(days=when.weekday())].append(day)
    last_monday = today - timedelta(days=today.weekday() + 7)  # the last week fully past
    if not weeks.get(last_monday) or not _week_done(weeks[last_monday]):
        return []
    # A week with no strength day neither continues nor breaks it.
    done_weeks = 0
    first_monday = last_monday
    for monday in sorted((m for m in weeks if m <= last_monday), reverse=True):
        if not _week_done(weeks[monday]):
            break
        done_weeks, first_monday = done_weeks + 1, monday
    if done_weeks % STREAK_WEEKS:
        return []
    return [_row("streak", f"streak:{first_monday}:{done_weeks}", (last_monday + timedelta(days=6)).isoformat(),
                 RANKS["streak"] + done_weeks, count=done_weeks)]


def find_achievements(sets: list[dict], strength_days: list[dict], new_ids, today: date) -> list[dict]:
    """Every achievement her data holds tonight, rarest first, one per key. `sets`: `read_exercise_sets` rows of the
    exercises in the new sessions; `strength_days`: her non-replaced strength days up to today (`{id, scheduled_date,
    status, moved}`, `moved`: a copy the night moved after a skip or miss); `new_ids`: the sessions saved tonight."""
    found, keys = [], set()
    for row in _session_finds(strength_days) + _streak_finds(strength_days, today) + _set_finds(sets, set(new_ids)):
        if row["achievement_key"] not in keys:
            keys.add(row["achievement_key"])
            found.append(row)
    return sorted(found, key=lambda row: -row["rank"])


def _read_strength_days(database: Database, user_id: str, today: date) -> list[dict]:
    return database.execute(
        "SELECT w.id, w.scheduled_date, w.status,"
        " COALESCE(a.source = 'nightly' AND a.kind IN ('skip', 'missed'), 0) AS moved"
        " FROM workouts w LEFT JOIN adjustments a ON a.id = w.adjustment_id"
        " WHERE w.user_id = ? AND w.type = 'strength' AND w.status != 'replaced' AND w.scheduled_date <= ?",
        (user_id, today.isoformat()))


def save_new_achievements(database: Database, user_id: str, today: date, workout_ids, dry_run: bool = False
                          ) -> list[str]:
    """Find her achievements tonight (best and gain only in `workout_ids`, the sessions saved tonight) and save each
    not yet saved, quiet, in one batch; the status line (a count only). `dry_run`: saves nothing."""
    ids = sorted(set(workout_ids))
    exercise_ids = [row["exercise_id"] for row in database.execute(
        "SELECT DISTINCT exercise_id FROM strength_sets"
        f" WHERE user_id = ? AND workout_id IN ({', '.join('?' * len(ids))})", (user_id, *ids))] if ids else []
    found = find_achievements(read_exercise_sets(database, user_id, exercise_ids),
                              _read_strength_days(database, user_id, today), ids, today)
    saved = {row["achievement_key"] for row in database.execute(
        "SELECT achievement_key FROM strength_achievements WHERE user_id = ?", (user_id,))}
    new = [row for row in found if row["achievement_key"] not in saved]
    if dry_run:
        return [f"strength: achievements would save {len(new)}"]
    if new:
        database.batch([
            ("INSERT INTO strength_achievements (id, user_id, kind, achievement_key, workout_id, achieved_on, found_on,"
             " exercise_id, exercise_name, weight_raw, reps, baseline_weight_raw, count, rank, state)"
             " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
             (str(uuid.uuid4()), user_id, row["kind"], row["achievement_key"], row["workout_id"], row["achieved_on"],
              today.isoformat(), row["exercise_id"], row["exercise_name"], row["weight_raw"], row["reps"],
              row["baseline_weight_raw"], row["count"], row["rank"], NEW_STATE))
            for row in new])
    return [f"strength: achievements saved {len(new)}"]
