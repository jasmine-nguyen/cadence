"""The next strength session's weights (and, with the tone goal, reps) from what she lifted last time: plain code, no
Claude (ADR-009).

For each weighted exercise of an upcoming strength day, her last session of the same exercise id decides:
her own change on the machine is where she starts (raised or lowered, whatever its size, up to the attachment's
`SAFETY_MAX_KG`); every rep hit at the planned weight is one step harder (`running`: +`STEP_KG`; `tone`: +1 rep a set
up to `TONE_TOP_REPS`, then +`STEP_KG` with reps back to `TONE_RESET_REPS`); missed reps keep the weight; missed reps
two sessions in a row go down a step. No step up on a day in an easier few days (poor recovery, her cycle's easy
window, after "Something hurts": `plan_easing.ease_windows`), and a miss on such a day (`held`) never counts. After
`BREAK_DAYS` without strength a focus starts a step lower. Sets, rest, mode and order never change; bodyweight
exercises stay at 0.

The weight she finished on is her last set with reps done (a skipped set can be saved at 0). Within half a step of the
planned weight it counts as the planned weight; further off it's her own change, kept as read (never rounded onto
Cadence's step grid, so she never raises it twice). With tone, reps carry on only from a workout written for the same
goal and length. A reading above the cap is left alone (`unreadable`). Every weight is at least one step, and at most
the most she has lifted (with reps done) plus one step, under the cap; the coach's checks use the same limit
(`exercise_ceilings_kg`).

Weights are kg per hand, in what's read and in what's sent, through `strength_results.SPEEDIANCE_WEIGHT_TO_KG`: a
working assumption until the manual check (docs/pending-manual-checks.md).

`apply_strength_progression` rewrites upcoming planned strength days of the active plan not yet sent to the GM2,
saving why on each (`workouts.strength_progress_json`). The app server calls it after a strength change, so this module
stays free of COROS and Claude imports. Health data: never print or log weights, reps or ids.
"""

import json
from datetime import date, timedelta

from backend.db import Database
from backend.menstrual_cycle import read_period_starts, summarise_cycle
from backend.plan_easing import ease_windows
from backend.plan_validation import estimate_strength_seconds
from backend.recovery_signals import RECOVERY_WINDOW_DAYS, read_daily_signals, summarise_recovery
from backend.strength_days import strength_sql, unsent_sql
from backend.strength_results import read_exercise_sets, weight_kg
from backend.workout_feedback import read_pain_ease_until

# kg per hand (a working assumption, above). One step harder, or easier.
STEP_KG = {"barbell": 1.0, "dual_handles": 0.5, "single_handle": 0.5, "tricep_rope": 0.5}
# The only sanity limit: nothing is ever sent above it, and a reading above it is ignored.
SAFETY_MAX_KG = {"barbell": 40, "dual_handles": 25, "single_handle": 15, "tricep_rope": 25}
TONE_TOP_REPS = 15  # tone: reps rise one a set up to here, then the weight steps up
TONE_RESET_REPS = 10  # ... and reps go back to this
BREAK_DAYS = 14  # this long since her last session: start a step lower

FIRST_TIME, UNREADABLE = "first_time", "unreadable"
STEP_WEIGHT, STEP_REPS = "step_weight", "step_reps"
RAISED, RAISED_MISSED, LOWERED = "raised", "raised_missed", "lowered"
HELD_MISSED, DOWN, HELD_EASY, AFTER_BREAK = "held_missed", "down", "held_easy", "after_break"
NEW_REPS = "new_reps"  # tone after a goal or length change: the new workout's reps, no step up
AT_LIMIT = "at_limit"  # a step up or down the cap or the floor left at the weight she finished on
_STEPS_UP = (STEP_WEIGHT, STEP_REPS)


def _kg(weight: float) -> float:
    """To 0.1 kg, as an int when whole (so the JSON stays as the coach wrote it)."""
    value = round(weight, 1)
    return int(value) if value == int(value) else value


def most_lifted_kg(weights_kg, accessory: str) -> float | None:
    """The heaviest of these weights (sets with reps done), readings above the cap left out; None with none."""
    return max((w for w in weights_kg if w is not None and 0 < w <= SAFETY_MAX_KG[accessory]), default=None)


def ceiling_kg(most: float | None, accessory: str) -> float:
    """The most Cadence may plan: what she has lifted plus one step, never above the cap."""
    cap = SAFETY_MAX_KG[accessory]
    return cap if most is None else _kg(min(most + STEP_KG[accessory], cap))


def _finished_kg(session: dict) -> float | None:
    done = [s["weight_kg"] for s in session["sets"] if s["reps_done"]]
    return done[-1] if done else None


def _hit(session: dict) -> bool:
    """Every counted set reached its target, with no fewer sets done than planned. A 0-rep set is a miss; reps not
    counted (NULL) never are."""
    planned, sets = session["planned_sets"], session["sets"]
    if len(sets) < len(planned):
        return False
    for index, one in enumerate(sets):
        target = one["target_reps"]
        if target is None and planned:
            target = planned[min(index, len(planned) - 1)]["reps"]
        if one["reps_done"] is not None and one["reps_done"] < (target or 0):
            return False
    return True


def next_exercise(history: list[dict], planned: dict, accessory: str | None, goal: str, held: bool,
                  after_break: bool, rep_rise: bool = True,
                  session_seconds: int | None = None) -> tuple[list[dict], str | None]:
    """An upcoming exercise's sets and why (a reason code; None for a bodyweight or unknown attachment, left as is).

    `history`: her sessions of this exercise id, newest first: `{date, held, planned_sets, sets: [{target_reps,
    reps_done, weight_kg}]}`, `planned_sets` as that day's workout held them and `held` that day's saved
    `strength_progress_json.held` (missing or unreadable: not held), and `goal` and `seconds` the strength goal and
    session length that day's workout was written for. `planned`: the upcoming exercise (`{id, title, sets}`), written
    for `goal` and `session_seconds`. `held`: the upcoming day is in an easier few days. `rep_rise` False turns a tone
    rep rise into a weight step with reps unchanged (the session-length fit).

    A finished weight within half a step of the planned one counts as the planned weight (the machine's unit
    rounding); further off, it's her own change and kept as read. Tone reps carry on from last time's plan only when
    that workout was written for the same goal and length; otherwise (a goal or length change) the upcoming workout's
    reps stand and the weight doesn't step up (`new_reps`). Pure."""
    sets = planned["sets"]
    step = STEP_KG.get(accessory)
    if step is None or not any(s["weight"] for s in sets):
        return [dict(s) for s in sets], None
    if not history:
        return [dict(s) for s in sets], FIRST_TIME
    last = history[0]
    finished = _finished_kg(last)
    planned_kg = last["planned_sets"][-1]["weight"] if last["planned_sets"] else None
    if finished is None or planned_kg is None or finished > SAFETY_MAX_KG[accessory]:
        return [dict(s) for s in sets], UNREADABLE
    hit = _hit(last)
    same_workout = last.get("goal") == goal and last.get("seconds") == session_seconds
    if goal == "tone" and same_workout:  # reps carry on from last time's plan, not the standing workout's copy
        last_planned = last["planned_sets"]
        base_reps = [last_planned[min(i, len(last_planned) - 1)]["reps"] for i in range(len(sets))]
    else:
        base_reps = [s["reps"] for s in sets]
    reps = base_reps
    if abs(finished - planned_kg) < step / 2:
        finished = planned_kg
    if finished < planned_kg:
        weight, reason = finished, LOWERED
    elif finished > planned_kg:
        weight, reason = finished, RAISED if hit else RAISED_MISSED
    elif not hit:
        previous = history[1] if len(history) > 1 else None
        twice = not last["held"] and previous is not None and not previous["held"] and not _hit(previous)
        weight, reason = (finished - step, DOWN) if twice else (finished, HELD_MISSED)
    elif held:
        weight, reason = finished, HELD_EASY
    elif goal == "tone" and not same_workout:
        weight, reason = finished, NEW_REPS
    elif goal == "tone" and rep_rise and min(base_reps) < TONE_TOP_REPS:
        weight, reason = finished, STEP_REPS
        reps = [r + 1 if r < TONE_TOP_REPS else r for r in base_reps]
    else:
        weight, reason = finished + step, STEP_WEIGHT
        if goal == "tone" and rep_rise:  # every set at the top: heavier, and back to the reset
            reps = [TONE_RESET_REPS] * len(sets)
    if after_break:
        weight = (finished if reason in _STEPS_UP else weight) - step
        reps, reason = base_reps, AFTER_BREAK
    # Her finished weight counts as lifted as snapped, so a rounded read never holds the step back.
    most = most_lifted_kg([finished] + [s["weight_kg"] for session in history for s in session["sets"]
                                        if s["reps_done"]], accessory)
    weight = _kg(max(min(weight, ceiling_kg(most, accessory)), step))
    if reason in (STEP_WEIGHT, DOWN, AFTER_BREAK) and weight == _kg(finished):  # the limits undid the step
        reps, reason = base_reps, AT_LIMIT
    return [{**s, "weight": weight if s["weight"] else s["weight"], "reps": reps[i]} for i, s in enumerate(sets)], reason


def exercise_ceilings_kg(database: Database, user_id: str) -> dict[int, float]:
    """Exercise id → the most Cadence may plan for an exercise she has done (with reps), for the coach's request
    and checks. Bodyweight and unknown attachments are left out, as are readings above the cap."""
    accessories = _accessories(database, user_id)
    weights: dict[int, list] = {}
    for row in database.execute("SELECT exercise_id, weight_raw FROM strength_sets WHERE user_id = ?"
                                " AND reps_done > 0", (user_id,)):
        weights.setdefault(row["exercise_id"], []).append(weight_kg(row["weight_raw"]))
    ceilings = {}
    for exercise_id, lifted in weights.items():
        accessory = accessories.get(exercise_id)
        if accessory in STEP_KG and (most := most_lifted_kg(lifted, accessory)) is not None:
            ceilings[exercise_id] = ceiling_kg(most, accessory)
    return ceilings


def _accessories(database: Database, user_id: str) -> dict[int, str]:
    # Not `exercise_catalog.read_exercise_catalog`: importing that module loads COROS, and the app server calls this.
    return {row["exercise_id"]: row["accessory"] for row in database.execute(
        "SELECT exercise_id, accessory FROM exercise_catalog WHERE user_id = ?", (user_id,))}


def _json(text: str | None):
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


def _upcoming_days(database: Database, user_id: str, today: date) -> list[dict]:
    return database.execute(
        "SELECT w.id, w.scheduled_date, w.session_type, w.steps_json, w.strength_progress_json,"
        " COALESCE(w.strength_goal, p.strength_goal) AS strength_goal, w.planned_duration_seconds,"
        " p.strength_session_minutes"
        " FROM workouts w JOIN plans p ON p.id = w.plan_id"
        f" WHERE w.user_id = ? AND {strength_sql('w')} AND w.status = 'planned' AND p.status = 'active'"
        f" AND w.scheduled_date > ? AND w.steps_json IS NOT NULL AND {unsent_sql('w')}"
        " ORDER BY w.scheduled_date, w.id", (user_id, today.isoformat()))


def _histories(database: Database, user_id: str, exercise_ids) -> dict[int, list[dict]]:
    """Exercise id → her sessions of it, newest first, in `next_exercise`'s shape."""
    rows = read_exercise_sets(database, user_id, exercise_ids)
    workout_ids = sorted({row["workout_id"] for row in rows})
    workouts = {row["id"]: row for row in database.execute(
        "SELECT w.id, w.steps_json, w.strength_progress_json, w.planned_duration_seconds,"
        " COALESCE(w.strength_goal, p.strength_goal) AS strength_goal FROM workouts w LEFT JOIN plans p"
        f" ON p.id = w.plan_id WHERE w.id IN ({', '.join('?' * len(workout_ids))})",
        tuple(workout_ids))} if workout_ids else {}
    sessions: dict[tuple, dict] = {}
    for row in rows:
        key = (row["exercise_id"], row["scheduled_date"], row["workout_id"])
        if key not in sessions:
            workout = workouts.get(row["workout_id"], {})
            plan = _json(workout.get("steps_json")) or {}
            exercise = next((e for e in plan.get("exercises") or [] if isinstance(e, dict)
                             and e.get("id") == row["exercise_id"]), {})
            progress = _json(workout.get("strength_progress_json"))
            sessions[key] = {"date": row["scheduled_date"], "planned_sets": exercise.get("sets") or [],
                             "held": isinstance(progress, dict) and progress.get("held") is True,
                             "goal": workout.get("strength_goal"), "seconds": workout.get("planned_duration_seconds"),
                             "sets": []}
        sessions[key]["sets"].append({"target_reps": row["target_reps"], "reps_done": row["reps_done"],
                                      "weight_kg": weight_kg(row["weight_raw"])})
    histories: dict[int, list[dict]] = {}
    for key in sorted(sessions, key=lambda k: (k[1], k[2]), reverse=True):
        histories.setdefault(key[0], []).append(sessions[key])
    return histories


def _progressed(exercises: list[dict], histories, accessories, goal: str, held: bool, after_break: bool,
                session_seconds: int, written_seconds: int | None) -> tuple[list[dict], dict]:
    """The day's exercises with their next sets, and the reasons by exercise id. A tone rep rise that makes the
    session too long becomes a weight step, the last exercise first, until it fits. `written_seconds`: the length the
    day's workout was written for."""
    def one(exercise, rep_rise=True):
        return next_exercise(histories.get(exercise["id"], []), exercise, accessories.get(exercise["id"]), goal, held,
                             after_break, rep_rise, written_seconds)

    results = [one(exercise) for exercise in exercises]
    for index in reversed(range(len(exercises))):
        if estimate_strength_seconds([{**e, "sets": r[0]} for e, r in zip(exercises, results)]) <= session_seconds:
            break
        if results[index][1] == STEP_REPS:
            results[index] = one(exercises[index], rep_rise=False)
    new = [{**exercise, "sets": sets} for exercise, (sets, _) in zip(exercises, results)]
    reasons = {str(exercise["id"]): {"reason": reason, "weightKg": sets[-1]["weight"] if sets else None,
                                     "reps": sets[-1]["reps"] if goal == "tone" and sets else None}
               for exercise, (sets, reason) in zip(exercises, results) if reason is not None}
    return new, reasons


def apply_strength_progression(database: Database, user_id: str, today: date | str,
                               dry_run: bool = False) -> list[str]:
    """Give her upcoming planned strength days (after `today`, active plan, with exercises, not sent to the GM2) their
    next weights and reps from her saved sets, in one batch, only where something changed. A rerun changes nothing;
    with no saved results no weight or rep changes, but each day still saves whether it's `held`, so a miss on an
    eased first session never counts. `dry_run` writes nothing. Returns status lines (counts only)."""
    today = date.fromisoformat(str(today))
    days = [(row, plan) for row in _upcoming_days(database, user_id, today)
            if isinstance(plan := _json(row["steps_json"]), dict) and isinstance(plan.get("exercises"), list)]
    exercise_ids = {e["id"] for _, plan in days for e in plan["exercises"] if isinstance(e, dict) and "id" in e}
    if not days:
        return []
    histories = _histories(database, user_id, exercise_ids) if exercise_ids else {}
    accessories = _accessories(database, user_id)
    [last] = database.execute("SELECT MAX(scheduled_date) AS day FROM strength_sets WHERE user_id = ?", (user_id,))
    last_session = date.fromisoformat(last["day"]) if last["day"] else None
    windows = ease_windows(
        today, summarise_recovery(read_daily_signals(
            database, user_id, today - timedelta(days=RECOVERY_WINDOW_DAYS - 1), today), today),
        summarise_cycle(read_period_starts(database, user_id), today), [], read_pain_ease_until(database, user_id))
    first_by_focus: dict[str, date] = {}
    for row, _ in days:  # by date: the first is each focus's earliest
        first_by_focus.setdefault(row["session_type"], date.fromisoformat(row["scheduled_date"]))

    statements = []
    for row, plan in days:
        day = date.fromisoformat(row["scheduled_date"])
        held = any(day <= window["last_day"] for window in windows.values())
        after_break = (last_session is not None
                       and (first_by_focus[row["session_type"]] - last_session).days >= BREAK_DAYS)
        exercises, reasons = _progressed(plan["exercises"], histories, accessories, row["strength_goal"], held,
                                         after_break, row["strength_session_minutes"] * 60,
                                         row["planned_duration_seconds"])
        new_plan, progress = {**plan, "exercises": exercises}, {"held": held, "exercises": reasons}
        if new_plan == plan and progress == _json(row["strength_progress_json"]):
            continue
        statements.append((
            "UPDATE workouts SET steps_json = ?, strength_progress_json = ? WHERE id = ? AND status = 'planned'"
            f" AND steps_json = ? AND {unsent_sql('workouts')}",
            (json.dumps(new_plan), json.dumps(progress), row["id"], row["steps_json"])))
    if dry_run:
        return [f"would set the next strength weights on {len(statements)} day(s)"]
    if statements:
        database.batch(statements)
    return [f"strength: next weights set on {len(statements)} day(s)"]


_LINES = {  # why an upcoming exercise's weight or reps changed; first_time, unreadable, new_reps and at_limit say nothing
    STEP_WEIGHT: "Up to {kg} kg: you hit every rep last time.",
    STEP_REPS: "Up to {reps} reps: you hit every rep last time.",
    RAISED: "{kg} kg: where you finished last time.",
    RAISED_MISSED: "{kg} kg: where you finished last time.",
    LOWERED: "{kg} kg: the weight you dropped to last time.",
    HELD_MISSED: "Same again: a few reps short last time.",
    DOWN: "Down to {kg} kg: reps were short twice in a row.",
    HELD_EASY: "Same weight: an easier few days.",
    AFTER_BREAK: "Down to {kg} kg: easing back in after a break.",
}


def progress_lines(progress_json: str | None) -> dict[str, str]:
    """Exercise id → the strength page's line on why its weight or reps changed, from a day's saved
    `strength_progress_json` (missing or unreadable: none)."""
    progress = _json(progress_json)
    exercises = progress.get("exercises") if isinstance(progress, dict) else None
    if not isinstance(exercises, dict):
        return {}
    lines = {}
    for exercise_id, entry in exercises.items():
        line = _LINES.get(entry.get("reason")) if isinstance(entry, dict) else None
        if line is None:
            continue
        weight, reps = entry.get("weightKg"), entry.get("reps")
        if ("{kg}" in line and not isinstance(weight, (int, float))) or ("{reps}" in line and not isinstance(reps, int)):
            continue
        lines[exercise_id] = line.format(kg=_kg(weight) if "{kg}" in line else None, reps=reps)
    return lines
