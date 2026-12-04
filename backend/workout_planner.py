"""Planner interface: what any AI provider must return for a suggested week.

Stdlib only, so the plan shape and its checks don't depend on any provider's SDK.
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Optional, Protocol

if TYPE_CHECKING:
    from backend.weekly_split import WeeklySplit

SESSION_TYPES = ("rest", "easy_run", "walk_run", "long_easy_run", "strides", "cross_training", "strength")

# Statuses a planner can report. `malformed`: not JSON or the wrong shape; `invalid`: breaks a coaching rule.
STATUSES = ("ok", "refusal", "api_error", "malformed", "invalid", "max_tokens")

# Structured-output schema. Keep to what structured outputs support: no numeric
# minimum/maximum and no maxItems; parse_week enforces counts and ranges.
PLAN_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "days": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                    "session_type": {"type": "string", "enum": list(SESSION_TYPES)},
                    "title": {"type": "string", "description": "A few words, e.g. Upper body and core"},
                    "duration_min": {"type": "integer", "description": "Total minutes; 0 on rest days"},
                    "hr_target": {"type": "string", "description": "Heart-rate target, empty on rest days"},
                    "reason": {"type": "string", "description": "One line"},
                },
                "required": ["date", "session_type", "title", "duration_min", "hr_target", "reason"],
                "additionalProperties": False,
            },
        },
        "rationale": {"type": "string"},
    },
    "required": ["days", "rationale"],
    "additionalProperties": False,
}

# A new multi-week plan. Same structured-output limits as above; `backend/plan_validation.py` checks replies.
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


# One GM2 strength session in speediance-cli's plan format, plus a title and rationale. Code names it on the
# machine (`Cadence · <title>`); `plan_validation.check_strength_workout` checks ids, weights and limits.
STRENGTH_FOCUSES = ("legs", "upper_core")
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


@dataclass
class PlannedDay:
    date: str
    session_type: str
    title: str
    duration_min: int
    hr_target: str
    reason: str


@dataclass
class WeekPlan:
    days: list[PlannedDay]
    rationale: str


@dataclass
class PlanResult:
    ok: bool
    status: str
    plan: Optional[WeekPlan] = None
    error_type: Optional[str] = None
    usage: dict = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)  # the coaching rules an `invalid` week broke


class Planner(Protocol):
    def suggest_week(self, data: dict, plan_dates: list[str], split: "WeeklySplit") -> PlanResult: ...


def parse_week(obj, plan_dates: list[str]) -> WeekPlan:
    """Check a decoded reply and turn it into a WeekPlan. Raises ValueError if it's off."""
    if not isinstance(obj, dict):
        raise ValueError("reply is not an object")
    days = obj.get("days")
    rationale = obj.get("rationale")
    if not isinstance(days, list) or len(days) != 7:
        raise ValueError("expected exactly 7 days")
    if not isinstance(rationale, str) or not rationale.strip():
        raise ValueError("missing rationale")

    parsed = []
    for day in days:
        if not isinstance(day, dict):
            raise ValueError("day is not an object")
        session_type = day.get("session_type")
        minutes = day.get("duration_min")
        if session_type not in SESSION_TYPES:
            raise ValueError(f"unknown session type {session_type!r}")
        if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes < 0:
            raise ValueError("duration_min must be a whole number >= 0")
        if session_type == "rest" and minutes != 0:
            raise ValueError("rest days must have 0 minutes")
        parsed.append(
            PlannedDay(
                date=str(day.get("date")),
                session_type=session_type,
                title=str(day.get("title") or ""),
                duration_min=minutes,
                hr_target=str(day.get("hr_target") or ""),
                reason=str(day.get("reason") or ""),
            )
        )

    if [day.date for day in parsed] != list(plan_dates):
        raise ValueError("dates don't match the requested week")
    return WeekPlan(days=parsed, rationale=rationale)


def format_failure(label: str, result: dict) -> str:
    """A failed result's line (e.g. "No plan: status=..."), then any problems its reply failed."""
    return "\n".join([f"{label}: status={result.get('status')} error_type={result.get('error_type')}"]
                     + [f"  - {problem}" for problem in result.get("problems", [])])
