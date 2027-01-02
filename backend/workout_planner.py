"""Planner interface: what any AI provider must return for a new plan, an adjustment, a check-in or a
strength workout.

Stdlib only, so the reply shapes don't depend on any provider's SDK.
"""

# Statuses a planner can report. `malformed`: not JSON or the wrong shape; `invalid`: breaks a coaching rule.
STATUSES = ("ok", "refusal", "api_error", "malformed", "invalid", "max_tokens")

# A new multi-week plan. Keep to what structured outputs support: no numeric minimum/maximum and no maxItems;
# `backend/plan_validation.py` checks replies, counts and ranges included.
NEW_PLAN_SESSION_TYPES = ("walk_run", "easy_run", "long_easy_run", "strides", "fartlek", "intervals", "benchmark", "strength")
PLAN_PHASES = ("walk_run", "build", "intervals", "goal")
STEP_KINDS = ("walk", "run")
STEP_EFFORTS = ("easy", "steady", "hard")


def _object(properties: dict) -> dict:
    return {"type": "object", "properties": properties, "required": list(properties), "additionalProperties": False}


PLAN_WORKOUT_SCHEMA = _object({
    "date": {"type": "string", "description": "YYYY-MM-DD"},
    "week": {"type": "integer"},
    "session_type": {"type": "string", "enum": list(NEW_PLAN_SESSION_TYPES)},
    "title": {"type": "string"},
    "duration_min": {"type": "integer"},
    "hr_target": {"type": "string"},
    "blocks": {"type": "array", "items": _object({
        "repeat": {"type": "integer"},
        "steps": {"type": "array", "items": _object({
            "kind": {"type": "string", "enum": list(STEP_KINDS)},
            "effort": {"type": "string", "enum": list(STEP_EFFORTS)},
            "duration_s": {"type": "integer"},
        })},
    })},
    "why_today": {"type": "string"},
})


NEW_PLAN_JSON_SCHEMA = _object({
    "weeks_total": {"type": "integer"},
    "weeks": {"type": "array", "items": _object({
        "week": {"type": "integer"},
        "title": {"type": "string", "description": "2-4 words shown in the app, e.g. Ease back in"},
        "phase": {"type": "string", "enum": list(PLAN_PHASES)},
        "deload": {"type": "boolean"},
        "weekly_run_min": {"type": "integer"},
        "focus": {"type": "string"},
    })},
    # Training days only: any date not listed is a rest day.
    "workouts": {"type": "array", "items": PLAN_WORKOUT_SCHEMA},
    "rationale": {"type": "string"},
})

# Tonight's decision: no change, or a list of changes to the coming week, each with its WHY TODAY reason.
# Like new plans, replies are checked by `backend/plan_validation.py`.
ADJUSTMENT_ACTIONS = ("add", "move", "remove", "modify")
ADJUSTMENT_KINDS = ("missed", "fatigue", "period", "sick", "reschedule", "skip", "pause")  # a subset of adjustments.kind

ADJUSTMENT_JSON_SCHEMA = _object({
    "no_change": {"type": "boolean"},
    "changes": {"type": "array", "items": _object({
        "action": {"type": "string", "enum": list(ADJUSTMENT_ACTIONS)},
        "kind": {"type": "string", "enum": list(ADJUSTMENT_KINDS)},
        "workout_id": {"type": "string", "description": "Empty for add"},
        "from_date": {"type": "string", "description": "YYYY-MM-DD, the workout's current date; empty for add"},
        "date": {"type": "string", "description": "YYYY-MM-DD where it lands; for remove, the date removed"},
        "workout": {"anyOf": [PLAN_WORKOUT_SCHEMA, {"type": "null"}]},
        "reason": {"type": "string", "description": "The WHY TODAY line"},
    })},
    "summary": {"type": "string"},
})

# A missed-runs check-in: an adjustment, plus how far the goal date moves (whole restart weeks) and the restart
# weeks' workouts. `situation.check_in.allowed_goal_shift_days` narrows the shift; `check_check_in` checks it.
GOAL_SHIFT_DAYS = (0, 7, 14)
CHECK_IN_JSON_SCHEMA = _object({
    **ADJUSTMENT_JSON_SCHEMA["properties"],
    "goal_shift_days": {"type": "integer", "enum": list(GOAL_SHIFT_DAYS)},
    "restart_workouts": {"type": "array", "items": PLAN_WORKOUT_SCHEMA},
})

# A pace change: the weeks from `situation.replan_from` re-planned at the new progression and run cap (runs only:
# strength days stay as they are), and how far the goal date moves. `check_pace_change` checks it.
PACE_CHANGE_JSON_SCHEMA = _object({
    "weeks": NEW_PLAN_JSON_SCHEMA["properties"]["weeks"],
    "workouts": {"type": "array", "items": PLAN_WORKOUT_SCHEMA},
    "goal_shift_days": {"type": "integer", "enum": list(GOAL_SHIFT_DAYS)},
    "summary": {"type": "string"},
})


# One GM2 strength session in speediance-cli's plan format, plus a title and rationale. Code names it on the
# machine (`Cadence · <title>`); `plan_validation.check_strength_workout` checks ids, weights and limits.
STRENGTH_FOCUSES = ("legs", "full_body", "upper_core")
STRENGTH_MODES = (1,)  # 1 = Standard; the other modes are untested on her account
STRENGTH_WORKOUT_JSON_SCHEMA = _object({
    "title": {"type": "string", "description": "A few words, e.g. Upper body and core"},
    "exercises": {"type": "array", "items": _object({
        "id": {"type": "integer", "description": "An exercise id from her shortlist"},
        "title": {"type": "string", "description": "That exercise's name"},
        "sets": {"type": "array", "items": _object({
            "reps": {"type": "integer"},
            "weight": {"type": "number", "description": "kg; 0 for bodyweight"},
            "mode": {"type": "integer", "enum": list(STRENGTH_MODES)},
            "rest": {"type": "integer", "description": "seconds after the set"},
        })},
    })},
    "rationale": {"type": "string"},
})


def format_failure(label: str, result: dict) -> str:
    """A failed result's line (e.g. "No plan: status=..."), then any problems its reply failed."""
    return "\n".join([f"{label}: status={result.get('status')} error_type={result.get('error_type')}"]
                     + [f"  - {problem}" for problem in result.get("problems", [])])
