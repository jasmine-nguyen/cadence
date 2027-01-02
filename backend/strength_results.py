"""What she lifted on the Gym Monster 2 in a Cadence strength session: each set's target reps, reps done and weight,
and the session's length and total volume (`strength_sets`, `workouts.strength_volume_raw`).

The nightly check (before tomorrow's GM2 send, so the next session can use them) reads the GM2's recent sessions
through speediance-cli, matches each sent strength day of the last 7 days by its exact name (`strength_pushes`), done
or still planned, and reads each match's detail from Speediance's own API (`speediance_api`). Saving never marks a day
done (`strength_pushes.mark_done_from_machine` does, by its own rule). A day with results is never read again; a
failed read is one line and the next night tries again. Saved once: a rerun adds nothing.

Weights and volumes are saved as Speediance sends them; only `read_strength_results` converts them
(`SPEEDIANCE_WEIGHT_TO_KG`). The same reads also give the session's calories (list row), each set's top heart rate
and each exercise's three form scores (control, balance, steadiness; scale unconfirmed), 0 or missing = not recorded.
Rope speed, power and per-rep data are left out.

Commands, from the repo root (both print counts and field names only: never weights, names, ids or a reply):
  python -m backend.strength_results --backfill [--dry-run] [--user-id ID]  # every sent day, up to 180 days back;
      also fills in, once, the calories, heart rates and scores of sessions saved before they were kept
  python -m backend.strength_results --check --date YYYY-MM-DD [--user-id ID]  # how that day's session reads

Health data: never print or log the weights, heart rates, scores, calories, the session id, the exercise names or the
reply. The app server imports this module (`read_strength_results`): keep it free of COROS and Claude imports.
"""

import argparse
import json
import math
import subprocess
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, NamedTuple

from backend.account_logins import user_credentials
from backend.db import Database, connect
from backend.json_numbers import number_or_none
from backend.secrets import get_secrets
from backend.speediance_api import (SpeedianceReadError, SpeedianceSession, SpeedianceUnreachableError, field_names,
                                    read_machine_sessions)
from backend.speediance_client import Runner, SpeedianceCliError
from backend.user_time_zone import local_today

RESULTS_DAYS = 7  # today and the 6 days before: a failed read is retried for a week
BACKFILL_DAYS = 180
# The nightly step's time, in all: the session list, then each detail read with what's left (`backend/coach_calls.py`
# counts it in the night's worst case). Details left unread wait for the next night, like a failed read.
RESULTS_BUDGET_S = 45
LIST_TIMEOUT_S = 25  # the nightly session list, within the budget
MANUAL_LIST_TIMEOUT_S = 45  # the commands' session list, with no night to fit
READ_TIMEOUT_S = 20  # at most, each session's detail
MIN_READ_S = 5  # with less of the budget left, no further detail is read
# Session details read back in kg, per hand on a two-handle exercise (confirmed on her 31 Dec 2026 session), although
# the pinned tool converts to lb when it sends a workout (`speediance_client.push_plan`).
SPEEDIANCE_WEIGHT_TO_KG = 1.0
DETAIL_PATH = "app/trainingInfo/cttTrainingInfoDetail/{training_id}"


def majority_weight(weights: list[float]) -> float:
    """The weight most reps were done at; on a tie the lighter one; 0 with none."""
    counts = Counter(weight for weight in weights if number_or_none(weight) is not None)
    return min(counts, key=lambda weight: (-counts[weight], weight), default=0)


def best_set(sets) -> tuple[float, int] | None:
    """The best of `{weight_raw, reps_done}` sets as (weight, reps): the heaviest, then the most reps at that weight.
    Sets with no reps counted (NULL) or none done (0) are left out; None when none is left."""
    done = [(row["weight_raw"], row["reps_done"]) for row in sets if row["reps_done"]]
    return max(done, default=None)


def read_exercise_sets(database: Database, user_id: str, exercise_ids) -> list[dict]:
    """Her saved sets of these exercises, oldest first: `{workout_id, scheduled_date, exercise_id, exercise_name,
    set_index, target_reps, weight_raw, reps_done}`."""
    ids = sorted(set(exercise_ids))
    return database.execute(*exercise_sets_statement(user_id, ids)) if ids else []


def exercise_sets_statement(user_id: str, exercise_ids) -> tuple[str, tuple]:
    """The read behind `read_exercise_sets`, for a caller batching reads."""
    return ("SELECT workout_id, scheduled_date, exercise_id, exercise_name, set_index, target_reps, weight_raw,"
            " reps_done FROM strength_sets"
            f" WHERE user_id = ? AND exercise_id IN ({', '.join('?' * len(exercise_ids))})"
            " ORDER BY scheduled_date, workout_id, exercise_index, set_index", (user_id, *exercise_ids))


def _rep_weights(one_set: dict) -> list:
    detail = one_set.get("trainingInfoDetail")
    weights = detail.get("weights") if isinstance(detail, dict) else None
    return weights if isinstance(weights, list) else []


def _exercises(detail: Any) -> list[dict]:
    """The detail's exercises with an id, in order; anything else is passed over."""
    return [row for row in (detail if isinstance(detail, list) else [])
            if isinstance(row, dict) and isinstance(row.get("actionLibraryGroupId"), int)]


# `strength_sets` column → the exercise's field in Speediance's detail.
_SCORE_FIELDS = {"force_control_score": "forceControlScore", "bilateral_balance_score": "bilateralBalanceScore",
                 "amplitude_stable_score": "amplitudeStableScore"}
_EXTRA_COLUMNS = ("max_heart_rate", *_SCORE_FIELDS)


def _recorded(value) -> float | None:
    """A number the machine recorded: 0, below or not a number is None (not recorded)."""
    number = number_or_none(value)
    return number if number is not None and number > 0 else None


def _whole(value) -> int | None:
    number = _recorded(value)
    return None if number is None else round(number)


def _sets(exercise: dict) -> list[dict]:
    rows = exercise.get("finishedReps")
    return [row for row in (rows if isinstance(rows, list) else []) if isinstance(row, dict)]


class SessionDetail(NamedTuple):
    sets: list[dict]  # `strength_sets` values, the exercise's form scores on each of its sets
    volume: float | None  # the session's total volume; None without sets


def sets_from_detail(detail: Any, bodyweight_ids: set[int]) -> SessionDetail:
    """The session detail's sets as `strength_sets` values, and the session's total volume.

    `bodyweight_ids`: the exercises Cadence sent at weight 0. A set of one with no reps counted is NULL (not
    counted); a weighted set with none is 0 reps. Values are kept as Speediance sent them; a heart rate or score of
    0 is None (not recorded).
    """
    sets, volume = [], 0.0
    for exercise_index, exercise in enumerate(_exercises(detail)):
        exercise_id = exercise["actionLibraryGroupId"]
        exercise_sets = _sets(exercise)
        scores = {column: _whole(exercise.get(field)) for column, field in _SCORE_FIELDS.items()}
        for set_index, one_set in enumerate(exercise_sets):
            weights = _rep_weights(one_set)
            reps = number_or_none(one_set.get("finishedCount"))
            if exercise_id in bodyweight_ids and not reps and not weights:
                reps = None
            sets.append({
                "exercise_index": exercise_index, "set_index": set_index, "exercise_id": exercise_id,
                "exercise_name": str(exercise.get("actionLibraryName") or "").strip(),
                "target_reps": number_or_none(one_set.get("targetCount")), "reps_done": reps,
                "weight_raw": majority_weight(weights), "volume_raw": number_or_none(one_set.get("capacity")),
                "max_heart_rate": _recorded(one_set.get("maxHeartRate")), **scores,
            })
        total = number_or_none(exercise.get("totalCapacity"))
        volume += total if total is not None else sum(number_or_none(s.get("capacity")) or 0 for s in exercise_sets)
    return SessionDetail(sets, volume if sets else None)


def _sent_days(database: Database, user_id: str, first_day: date, last_day: date,
               needing_results: bool = True, needing_extras: bool = False) -> list[dict]:
    """Each sent strength day between the two dates: `{id, scheduled_date, steps_json, names}`, the sent names
    newest version first. `needing_results`: only planned or done days with no saved sets. `needing_extras`
    (with `needing_results` False): only planned or done days with saved sets whose calories, heart rates and scores
    were never read."""
    has_sets = "EXISTS (SELECT 1 FROM strength_sets r WHERE r.workout_id = s.id)"
    pending = (f" AND s.status IN ('planned', 'completed') AND NOT {has_sets}" if needing_results
               else f" AND s.status IN ('planned', 'completed') AND {has_sets} AND s.strength_extras_saved_at IS NULL"
               if needing_extras else "")
    rows = database.execute(
        "SELECT s.id, s.scheduled_date, s.steps_json, p.name FROM strength_pushes p JOIN workouts s"
        " ON s.id = p.workout_id WHERE p.user_id = ? AND p.status = 'sent'"
        f" AND p.scheduled_date BETWEEN ? AND ?{pending} ORDER BY s.scheduled_date, p.version DESC",
        (user_id, first_day.isoformat(), last_day.isoformat()))
    days: dict[str, dict] = {}
    for row in rows:
        day = days.setdefault(row["id"], {"id": row["id"], "scheduled_date": row["scheduled_date"],
                                          "steps_json": row["steps_json"], "names": []})
        day["names"].append(row["name"])
    return list(days.values())


def _matching_session(day: dict, sessions: list) -> dict | None:
    """The GM2 session carrying the day's newest sent name (by exact title), the longest one on a repeat."""
    for name in day["names"]:
        matches = [s for s in sessions if isinstance(s, dict) and s.get("title") == name]
        if matches:
            return max(matches, key=lambda s: number_or_none(s.get("duration_secs")) or 0)
    return None


def sent_sets(day: dict) -> dict[int, list]:
    """Exercise id → the sets Cadence sent for it; none when the saved workout is unreadable."""
    try:
        plan = json.loads(day["steps_json"] or "null")
    except ValueError:
        return {}
    exercises = plan.get("exercises") if isinstance(plan, dict) else None
    return {e["id"]: e.get("sets") or [] for e in (exercises if isinstance(exercises, list) else [])
            if isinstance(e, dict) and isinstance(e.get("id"), int)}


def _bodyweight_ids(day: dict) -> set[int]:
    return {exercise_id for exercise_id, sets in sent_sets(day).items()
            if sets and all(isinstance(s, dict) and not s.get("weight") for s in sets)}


def _now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _save_statements(user_id: str, day: dict, session: dict, sets: list[dict], volume) -> list[tuple[str, tuple]]:
    seconds = number_or_none(session.get("duration_secs"))
    return [
        ("UPDATE workouts SET actual_duration_seconds = ?, strength_volume_raw = ?, strength_calories = ?,"
         " strength_extras_saved_at = ? WHERE id = ? AND NOT EXISTS (SELECT 1 FROM strength_sets WHERE workout_id = ?)",
         (None if seconds is None else round(seconds), volume, _whole(session.get("calories")), _now_utc(),
          day["id"], day["id"])),
        *(("INSERT INTO strength_sets (workout_id, user_id, scheduled_date, exercise_index, set_index, exercise_id,"
           " exercise_name, target_reps, reps_done, weight_raw, volume_raw, max_heart_rate, force_control_score,"
           " bilateral_balance_score, amplitude_stable_score) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
           " ON CONFLICT DO NOTHING",
           (day["id"], user_id, day["scheduled_date"], s["exercise_index"], s["set_index"], s["exercise_id"],
            s["exercise_name"], s["target_reps"], s["reps_done"], s["weight_raw"], s["volume_raw"],
            *(s[column] for column in _EXTRA_COLUMNS)))
          for s in sets),
    ]


def _extras_statements(day: dict, session: dict, sets: list[dict]) -> list[tuple[str, tuple]]:
    """A saved session's calories, heart rates and scores only, once: its sets, reps and weights stay as saved."""
    return [
        *(("UPDATE strength_sets SET max_heart_rate = ?, force_control_score = ?, bilateral_balance_score = ?,"
           " amplitude_stable_score = ? WHERE workout_id = ? AND exercise_index = ? AND set_index = ?"
           " AND EXISTS (SELECT 1 FROM workouts WHERE id = ? AND strength_extras_saved_at IS NULL)",
           (*(s[column] for column in _EXTRA_COLUMNS), day["id"], s["exercise_index"], s["set_index"], day["id"]))
          for s in sets),
        ("UPDATE workouts SET strength_calories = ?, strength_extras_saved_at = ?"
         " WHERE id = ? AND strength_extras_saved_at IS NULL",
         (_whole(session.get("calories")), _now_utc(), day["id"])),
    ]


def _list_days(today: date, first_day: date) -> int:
    """How many days of sessions to list: from `first_day`, plus one as the tool's dates are the machine's UTC."""
    return (today - first_day).days + 2


def _read_detail(api: SpeedianceSession, session: dict, timeout: float = READ_TIMEOUT_S) -> Any:
    return api.get(DETAIL_PATH.format(training_id=session.get("training_id")), timeout=timeout)


class SavedResults(NamedTuple):
    lines: list[str]  # status lines: counts and error types only
    workout_ids: list[str]  # the sessions whose results this call saved


def save_strength_results(database: Database, creds: dict, user_id: str, today: date, dry_run: bool = False,
                          run: Runner = subprocess.run, first_day: date | None = None,
                          budget_s: float = RESULTS_BUDGET_S, list_timeout_s: float = LIST_TIMEOUT_S,
                          clock=time.monotonic, fill_extras: bool = False) -> SavedResults:
    """Save what she lifted in each sent strength session from `first_day` (default: 6 days ago) to today that has
    no results yet. Skips the Speediance login with no such day.
    `fill_extras` (the backfill only): also fill in, once, the calories, heart rates and scores of saved sessions
    that never had them read; their sets, reps and weights stay as saved.
    `dry_run`: lists the sessions, reads no detail, writes nothing. Never raises.
    `budget_s`: the whole step's seconds (`math.inf` for the backfill), `list_timeout_s` the session list's share;
    sessions it leaves unread, and every one after Speediance stops answering, wait for a later night.
    """
    first_day = first_day or today - timedelta(days=RESULTS_DAYS - 1)
    deadline = clock() + budget_s
    try:
        days = _sent_days(database, user_id, first_day, today)
        saved_days = _sent_days(database, user_id, first_day, today, needing_results=False,
                                needing_extras=True) if fill_extras else []
        if not days and not saved_days:
            return SavedResults([], [])
        sessions = read_machine_sessions(creds, _list_days(today, first_day), run=run, timeout=list_timeout_s)
        already_saved = {day["id"] for day in saved_days}
        matched = [(day, session) for day in days + saved_days if (session := _matching_session(day, sessions))]
        if dry_run:
            return SavedResults([f"would read {len(matched)} strength session(s)"], [])
        if not matched:
            return SavedResults(["strength: results saved for 0 session(s)"]
                                + (["strength: details filled for 0 session(s)"] if already_saved else []), [])
        api = SpeedianceSession(creds)
    except Exception as error:  # a failed read never fails the night; its text may hold her details
        return SavedResults([f"strength: results read failed ({type(error).__name__})"], [])
    saved_ids, filled, failures, left = [], 0, Counter(), 0
    for index, (day, session) in enumerate(matched):
        remaining = deadline - clock()
        if remaining < MIN_READ_S:
            left = len(matched) - index
            break
        try:
            detail = _read_detail(api, session, timeout=min(READ_TIMEOUT_S, remaining))
            sets, volume = sets_from_detail(detail, _bodyweight_ids(day))
            if not sets:  # nothing readable: left to retry
                continue
            if day["id"] in already_saved:
                database.batch(_extras_statements(day, session, sets))
                filled += 1
            else:
                database.batch(_save_statements(user_id, day, session, sets, volume))
                saved_ids.append(day["id"])
        except SpeedianceUnreachableError as error:  # the next read would wait as long: stop here
            failures[type(error).__name__] += 1
            left = len(matched) - index - 1
            break
        except Exception as error:  # one session's failure leaves the others
            failures[type(error).__name__] += 1
    lines = [f"strength: results saved for {len(saved_ids)} session(s)"]
    if already_saved:
        lines.append(f"strength: details filled for {filled} session(s)")
    if failures:
        lines.append(f"strength: results read failed for {sum(failures.values())}"
                     f" ({', '.join(sorted(failures))})")
    if left:
        lines.append(f"strength: results left for a later night: {left}")
    return SavedResults(lines, saved_ids)


def weight_kg(value):
    """A saved Speediance weight or volume in kg (`SPEEDIANCE_WEIGHT_TO_KG`), to 0.1; None stays None."""
    return None if value is None else round(value * SPEEDIANCE_WEIGHT_TO_KG, 1)


def read_strength_results(database: Database, workout_id: str) -> dict | None:
    """What she lifted in a strength session, in kg, for the app: `{minutes, volumeKg, calories, exercises: [{id,
    title, scores: {control, balance, steadiness} | None, sets: [{targetReps, reps, weightKg, maxHeartRate}]}]}`
    (`reps` None: not counted; calories, a score or a whole-bpm heart rate None: not recorded; `scores` None with
    none recorded); None with nothing saved."""
    rows = database.execute(
        "SELECT r.exercise_index, r.exercise_id, r.exercise_name, r.target_reps, r.reps_done, r.weight_raw,"
        " r.max_heart_rate, r.force_control_score, r.bilateral_balance_score, r.amplitude_stable_score,"
        " s.actual_duration_seconds, s.strength_volume_raw, s.strength_calories"
        " FROM strength_sets r JOIN workouts s ON s.id = r.workout_id"
        " WHERE r.workout_id = ? ORDER BY r.exercise_index, r.set_index", (workout_id,))
    if not rows:
        return None
    exercises: dict[int, dict] = {}
    for row in rows:
        if row["exercise_index"] not in exercises:  # the scores are the exercise's, on each of its sets
            scores = {"control": row["force_control_score"], "balance": row["bilateral_balance_score"],
                      "steadiness": row["amplitude_stable_score"]}
            exercises[row["exercise_index"]] = {
                "id": row["exercise_id"], "title": row["exercise_name"],
                "scores": scores if any(value is not None for value in scores.values()) else None, "sets": []}
        heart_rate = row["max_heart_rate"]
        exercises[row["exercise_index"]]["sets"].append({
            "targetReps": row["target_reps"], "reps": row["reps_done"], "weightKg": weight_kg(row["weight_raw"]),
            "maxHeartRate": None if heart_rate is None else round(heart_rate)})
    seconds = rows[0]["actual_duration_seconds"]
    return {"minutes": None if seconds is None else round(seconds / 60),
            "volumeKg": weight_kg(rows[0]["strength_volume_raw"]), "calories": rows[0]["strength_calories"],
            "exercises": list(exercises.values())}


def weight_ratio_category(read: float, sent: float) -> str:
    """How a read weight compares with the kg Cadence sent, as a category only (never the weights)."""
    ratio = read / sent
    for label, centre, spread in (("≈ same", 1, 0.1), ("≈ ×2", 2, 0.1), ("≈ ×2.2 (pounds)", 2.2, 0.1),
                                  ("≈ ×4.4 (pounds, both hands)", 4.4, 0.3), ("≈ ×0.5", 0.5, 0.05)):
        if abs(ratio - centre) <= spread:
            return label
    return "other"


def describe_session(day: dict, session: dict, detail: Any) -> list[str]:
    """`--check`'s lines for one session: field names, counts and weight-ratio categories only."""
    exercises = _exercises(detail)
    sets = [one for exercise in exercises for one in _sets(exercise)]
    sent = sent_sets(day)
    lines = [f"list row fields: {field_names([session])}",
             f"exercise fields: {field_names(exercises)}",
             f"set fields: {field_names(sets)}",
             f"trainingInfoDetail fields: {field_names(one.get('trainingInfoDetail') for one in sets)}",
             f"exercises read: {len(exercises)}, sent: {len(sent)},"
             f" ids matching a sent one: {sum(e['actionLibraryGroupId'] in sent for e in exercises)}"]
    ratios = Counter()
    for index, exercise in enumerate(exercises):
        planned = sent.get(exercise["actionLibraryGroupId"])
        read_sets = _sets(exercise)
        lines.append(f"exercise {index + 1}: sets sent {'?' if planned is None else len(planned)},"
                     f" read {len(read_sets)}")
        for read_set, sent_set in zip(read_sets, planned or []):
            read, kg = majority_weight(_rep_weights(read_set)), number_or_none(sent_set.get("weight"))
            if read and kg:
                ratios[weight_ratio_category(read, kg)] += 1
    short = sum((number_or_none(s.get("finishedCount")) or 0) < (number_or_none(s.get("targetCount")) or 0)
                for s in sets)
    empty = sum(not s.get("finishedCount") and not _rep_weights(s) for s in sets)
    lines += [f"sets with fewer reps than the target: {short}", f"sets with 0 reps and no weights: {empty}",
              "read weight against sent: " + (", ".join(f"{label} {count}" for label, count in ratios.most_common())
                                              or "no weighted sets to compare")]
    return lines


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Fill in earlier strength results, or check how a session reads.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--backfill", action="store_true", help="save every sent session without results yet,"
                      " and fill in calories, heart rates and scores once on those saved before")
    mode.add_argument("--check", action="store_true", help="print how --date's session reads (counts only)")
    parser.add_argument("--date", type=date.fromisoformat, help="with --check: the strength day, YYYY-MM-DD")
    parser.add_argument("--dry-run", action="store_true", help="with --backfill: list only, save nothing")
    parser.add_argument("--user-id", help="whose sessions (default: the only user)")
    args = parser.parse_args(argv)
    if args.check and not args.date:
        parser.error("--check needs --date")
    from backend.cli_errors import cli_failures, resolve_user_id  # here: it loads the COROS client, which the app
    # server (`read_strength_results`) never needs
    with cli_failures(safe_errors=(SpeedianceCliError, SpeedianceReadError), prefix="strength_results: ") as stage:
        secrets = get_secrets()
        database = connect(secrets)
        user_id = resolve_user_id(database, args.user_id)
        creds = user_credentials(database, secrets, user_id)
        today = local_today(None, datetime.now(timezone.utc))  # Melbourne, as every command
        stage.name = "Speediance read"
        if args.backfill:
            for line in save_strength_results(database, creds, user_id, today, dry_run=args.dry_run,
                                              first_day=today - timedelta(days=BACKFILL_DAYS - 1),
                                              budget_s=math.inf, list_timeout_s=MANUAL_LIST_TIMEOUT_S,
                                              fill_extras=True).lines:
                print(line)
            return
        days = _sent_days(database, user_id, args.date, args.date, needing_results=False)
        session = _matching_session(days[0], read_machine_sessions(
            creds, _list_days(today, args.date), timeout=MANUAL_LIST_TIMEOUT_S)) if days else None
        if session is None:
            print("no sent session found on the GM2 for that day")
            return
        detail = _read_detail(SpeedianceSession(creds), session)
        for line in describe_session(days[0], session, detail):
            print(line)


if __name__ == "__main__":
    main()
