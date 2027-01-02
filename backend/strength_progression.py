"""The next strength session's weights (and, with the tone goal, reps) from what she lifted last time: plain code, no
Claude (ADR-009). The rules are in `backend/README.md`, "Next strength weights".

`apply_strength_progression` rewrites upcoming planned strength days of the active plan not yet sent to the GM2,
saving why on each (`workouts.strength_progress_json`): nightly before tomorrow's send, and after a coach workout or an
app strength change is saved. The app server calls it, so this module stays free of COROS and Claude imports.
Health data: never print or log weights, reps or ids.
"""

import json
from datetime import date

from backend.db import Database
from backend.menstrual_cycle import period_starts_statement, summarise_cycle
from backend.plan_easing import ease_windows
from backend.plan_validation import estimate_strength_seconds
from backend.recovery_signals import (
    daily_signals_from_rows, daily_signals_statement, recovery_window_start, summarise_recovery,
)
from backend.strength_days import strength_sql, unsent_sql
from backend.strength_progress import sessions_by_exercise
from backend.strength_results import exercise_sets_statement, sent_sets, weight_kg
from backend.workout_feedback import pain_ease_until, pain_report_statement

# kg per hand (confirmed on her 31 Dec 2026 session, `strength_results.SPEEDIANCE_WEIGHT_TO_KG`). One step harder, or easier.
STEP_KG = {"barbell": 1.0, "dual_handles": 0.5, "single_handle": 0.5, "tricep_rope": 0.5}
# The only sanity limit: nothing is ever sent above it, and a reading above it is ignored.
SAFETY_MAX_KG = {"barbell": 40, "dual_handles": 25, "single_handle": 15, "tricep_rope": 25}
TONE_TOP_REPS = 15  # tone: reps rise one a set up to here, then the weight steps up
TONE_RESET_REPS = 10  # ... and reps go back to this
BREAK_DAYS = 14  # this long since her last session: start a step lower

FIRST_TIME, UNREADABLE = "first_time", "unreadable"
STEP_WEIGHT, STEP_REPS = "step_weight", "step_reps"
RAISED, LOWERED = "raised", "lowered"
HELD_MISSED, DOWN, HELD_EASY, AFTER_BREAK = "held_missed", "down", "held_easy", "after_break"
NEW_REPS = "new_reps"  # tone after a goal or length change: the new workout's reps, no step up
AT_LIMIT = "at_limit"  # a step up or down the cap or the floor left at the weight she finished on


def _kg(weight: float) -> float:
    """To 0.1 kg, as an int when whole (so the JSON stays as the coach wrote it)."""
    value = round(weight, 1)
    return int(value) if value == int(value) else value


def ceiling_kg(weights_kg, accessory: str) -> float | None:
    """The most Cadence may plan: the heaviest of these weights (sets with reps done) plus one step, never above the
    cap. Readings above the cap are left out; None with none left."""
    cap = SAFETY_MAX_KG[accessory]
    lifted = [weight for weight in weights_kg if 0 < weight <= cap]
    return _kg(min(max(lifted) + STEP_KG[accessory], cap)) if lifted else None


def _finished_kg(session: dict) -> float | None:
    done = [s["weight_kg"] for s in session["sets"] if s["reps_done"]]
    return done[-1] if done else None


def _planned_reps(planned_sets: list[dict], index: int) -> int:
    """The planned reps of set `index`; a set past the last planned one takes the last one's."""
    return planned_sets[min(index, len(planned_sets) - 1)]["reps"]


def _hit(session: dict) -> bool:
    """Every counted set reached its target, with no fewer sets done than planned. A 0-rep set is a miss; reps not
    counted (NULL) never are."""
    planned, sets = session["planned_sets"], session["sets"]
    if len(sets) < len(planned):
        return False
    for index, one in enumerate(sets):
        target = one["target_reps"]
        if target is None and planned:
            target = _planned_reps(planned, index)
        if one["reps_done"] is not None and one["reps_done"] < (target or 0):
            return False
    return True


def next_exercise(history: list[dict], planned: dict, accessory: str | None, goal: str, held: bool,
                  after_break: bool, rep_rise: bool = True,
                  written_seconds: int | None = None) -> tuple[list[dict], str | None]:
    """An upcoming exercise's sets and why (a reason code; None for a bodyweight or unknown attachment, left as is).

    `history`: her sessions of this exercise id, newest first: `{held, goal, seconds, planned_sets, sets: [{target_reps,
    reps_done, weight_kg}]}`, where `planned_sets`, `goal` and `seconds` are that day's workout and the goal and length
    it was written for, and `held` whether that day was in an easier few days. `planned`: the upcoming exercise
    (`{id, title, sets}`), written for `goal` and `written_seconds`. `held`: the upcoming day is in an easier few days.
    `rep_rise` False turns a tone rep rise into a weight step with reps unchanged (the session-length fit). Pure."""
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
    same_workout = last["goal"] == goal and last["seconds"] == written_seconds
    if goal == "tone" and same_workout:  # reps carry on from last time's plan, not the standing workout's copy
        base_reps = [_planned_reps(last["planned_sets"], index) for index in range(len(sets))]
    else:
        base_reps = [s["reps"] for s in sets]
    reps = base_reps
    if abs(finished - planned_kg) < step / 2:
        finished = planned_kg
    if finished < planned_kg:
        weight, reason = finished, LOWERED
    elif finished > planned_kg:
        weight, reason = finished, RAISED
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
        weight = min(weight, finished) - step
        reps, reason = base_reps, AFTER_BREAK
    # Her finished weight counts as lifted as snapped, so a rounded read never holds the step back.
    lifted = [finished, *(s["weight_kg"] for session in history for s in session["sets"] if s["reps_done"])]
    weight = _kg(max(min(weight, ceiling_kg(lifted, accessory) or step), step))
    if reason in (STEP_WEIGHT, DOWN, AFTER_BREAK) and weight == _kg(finished):  # the limits undid the step
        reps, reason = base_reps, AT_LIMIT
    return [{**s, "weight": weight if s["weight"] else s["weight"], "reps": reps[i]} for i, s in enumerate(sets)], reason


def exercise_ceilings_kg(database: Database, user_id: str) -> dict[int, float]:
    """Exercise id → the most Cadence may plan for an exercise she has done (with reps), for the coach's request
    and checks. Bodyweight and unknown attachments are left out, as are readings above the cap."""
    weights: dict[tuple, list] = {}
    for row in database.execute(
            "SELECT DISTINCT s.exercise_id, s.weight_raw, c.accessory FROM strength_sets s JOIN exercise_catalog c"
            " ON c.user_id = s.user_id AND c.exercise_id = s.exercise_id WHERE s.user_id = ? AND s.reps_done > 0",
            (user_id,)):
        weights.setdefault((row["exercise_id"], row["accessory"]), []).append(weight_kg(row["weight_raw"]))
    return {exercise_id: most for (exercise_id, accessory), lifted in weights.items()
            if accessory in STEP_KG and (most := ceiling_kg(lifted, accessory)) is not None}


def _json(text: str | None):
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


def _upcoming_days(database: Database, user_id: str, today: date) -> list[dict]:
    # The plan's user and IN ('active', 'paused') change no row: they let SQLite use the `one_active_plan` index
    # rather than read every strength day.
    return database.execute(
        "SELECT w.id, w.scheduled_date, w.session_type, w.steps_json, w.strength_progress_json,"
        " COALESCE(w.strength_goal, p.strength_goal) AS strength_goal, w.planned_duration_seconds,"
        " p.strength_session_minutes"
        " FROM workouts w JOIN plans p ON p.id = w.plan_id"
        f" WHERE w.user_id = ? AND {strength_sql('w')} AND w.status = 'planned' AND p.status = 'active'"
        " AND p.user_id = ? AND p.status IN ('active', 'paused')"
        f" AND w.scheduled_date > ? AND w.steps_json IS NOT NULL AND {unsent_sql('w')}"
        " ORDER BY w.scheduled_date, w.id", (user_id, user_id, today.isoformat()))


def _read_lifted(database: Database, user_id: str, exercise_ids: list[int], today: date) -> dict:
    """What the next weights depend on, in one trip: `histories` (exercise id → her sessions of it, newest first, in
    `next_exercise`'s shape), `accessories` (exercise id → attachment), `last_session` (her last session's date, any
    exercise, or None) and `held_until` (the last day of her easier few days, or None)."""
    sets_sql, sets_args = exercise_sets_statement(user_id, exercise_ids)
    set_rows, workout_rows, catalog_rows, [last], signal_rows, period_starts, [pain] = database.read_many([
        (sets_sql, sets_args),
        ("SELECT w.id, w.steps_json, w.strength_progress_json, w.planned_duration_seconds,"
         " COALESCE(w.strength_goal, p.strength_goal) AS strength_goal FROM workouts w LEFT JOIN plans p"
         f" ON p.id = w.plan_id WHERE w.id IN (SELECT workout_id FROM ({sets_sql}))", sets_args),
        # Not `exercise_catalog.read_exercise_catalog`: importing that module loads COROS.
        ("SELECT exercise_id, accessory FROM exercise_catalog WHERE user_id = ?", (user_id,)),
        ("SELECT MAX(scheduled_date) AS day FROM strength_sets WHERE user_id = ?", (user_id,)),
        daily_signals_statement(user_id, recovery_window_start(today), today),
        period_starts_statement(user_id),
        pain_report_statement(user_id),
    ])
    windows = ease_windows(today, summarise_recovery(daily_signals_from_rows(signal_rows), today),
                           summarise_cycle(period_starts, today), [], pain_ease_until(pain["hurts_at"]))
    return {"histories": _histories(set_rows, workout_rows),
            "accessories": {row["exercise_id"]: row["accessory"] for row in catalog_rows},
            "last_session": date.fromisoformat(last["day"]) if last["day"] else None,
            "held_until": max((window["last_day"] for window in windows.values()), default=None)}


def _histories(set_rows: list[dict], workout_rows: list[dict]) -> dict[int, list[dict]]:
    planned, written_for = {}, {}
    for row in workout_rows:
        progress = _json(row["strength_progress_json"])
        planned[row["id"]] = sent_sets(row)
        written_for[row["id"]] = {"goal": row["strength_goal"], "seconds": row["planned_duration_seconds"],
                                  "held": isinstance(progress, dict) and progress.get("held") is True}
    return {exercise_id: [{**written_for[session["workout_id"]],
                           "planned_sets": planned[session["workout_id"]].get(exercise_id, []),
                           "sets": [{**one, "weight_kg": weight_kg(one["weight_raw"])} for one in session["sets"]]}
                          for session in reversed(exercise["sessions"])]
            for exercise_id, exercise in sessions_by_exercise(set_rows).items()}


def _progressed(row: dict, exercises: list[dict], lifted: dict, held: bool,
                after_break: bool) -> tuple[list[dict], dict]:
    """The upcoming day `row`'s exercises with their next sets, and the reasons by exercise id. A tone rep rise that
    makes the session longer than the plan's length becomes a weight step, the last exercise first, until it fits."""
    goal, session_seconds = row["strength_goal"], row["strength_session_minutes"] * 60

    def one(exercise, rep_rise=True):
        return next_exercise(lifted["histories"].get(exercise["id"], []), exercise,
                             lifted["accessories"].get(exercise["id"]), goal, held, after_break, rep_rise,
                             row["planned_duration_seconds"])

    results = [one(exercise) for exercise in exercises]
    for index in reversed(range(len(exercises))):
        if estimate_strength_seconds([{**e, "sets": r[0]} for e, r in zip(exercises, results)]) <= session_seconds:
            break
        if results[index][1] == STEP_REPS:
            results[index] = one(exercises[index], rep_rise=False)
    new = [{**exercise, "sets": sets} for exercise, (sets, _) in zip(exercises, results)]
    reasons = {str(exercise["id"]): {"reason": reason, "weightKg": sets[-1]["weight"],
                                     "reps": sets[-1]["reps"] if goal == "tone" else None}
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
    if not days:
        return []
    lifted = _read_lifted(database, user_id, sorted({e["id"] for _, plan in days for e in plan["exercises"]}), today)
    last_session, held_until = lifted["last_session"], lifted["held_until"]
    first_by_focus: dict[str, date] = {}
    for row, _ in days:  # by date: the first is each focus's earliest
        first_by_focus.setdefault(row["session_type"], date.fromisoformat(row["scheduled_date"]))

    statements = []
    for row, plan in days:
        day = date.fromisoformat(row["scheduled_date"])
        held = held_until is not None and day <= held_until
        after_break = (last_session is not None
                       and (first_by_focus[row["session_type"]] - last_session).days >= BREAK_DAYS)
        exercises, reasons = _progressed(row, plan["exercises"], lifted, held, after_break)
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


def try_strength_progression(database: Database, user_id: str, today: date | str, label: str) -> list[str]:
    """`apply_strength_progression` for a caller its failure must never fail: it prints the error's type only, and the
    next night tries again."""
    try:
        return apply_strength_progression(database, user_id, today)
    except Exception as error:  # the type only: a message could quote her data
        print(f"{label}: strength next weights failed ({type(error).__name__})")
        return []


_LINES = {  # why an upcoming exercise's weight or reps changed; first_time, unreadable, new_reps and at_limit say nothing
    STEP_WEIGHT: "Up to {kg} kg: you hit every rep last time.",
    STEP_REPS: "Up to {reps} reps: you hit every rep last time.",
    RAISED: "{kg} kg: where you finished last time.",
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
