"""Today's planned workouts vs completed COROS activities.

Each planned workout gets the activity COROS linked to it: when a run is started from a calendar
entry on the watch, COROS stores the finished activity's id on that entry (`labelId`). The entry is
joined to the database row by `coros_name`. Never by length or activity name. Each activity pairs
with at most one workout (first row in `planned` order wins); unlinked activities are extras. A
workout never synced to the watch (no `coros_name`) can't be linked, so it reads missed.

A workout is `completed` when the activity reaches COMPLETE_SHARE of its planned minutes (or,
with no minutes, its planned distance), `partial` below that, `missed` with no activity.
"""

from dataclasses import dataclass
from datetime import date

from backend.coros_client import CompletedActivity
from backend.planned_workouts import planned_minutes

RUN_SPORT_TYPES = frozenset({100, 101, 102, 103})  # Running, Indoor, Trail, Track
COMPLETE_SHARE = 0.8  # forgives a short cool-down or an early watch stop, not a run cut in half


@dataclass
class WorkoutOutcome:
    workout_id: str
    title: str
    status: str  # "completed" | "partial" | "missed"
    activity_id: str | None
    planned_min: float | None
    actual_min: int | None


@dataclass
class DayComparison:
    outcomes: list[WorkoutOutcome]
    extras: list[CompletedActivity]  # every unmatched activity, for reporting

    @property
    def all_matched(self) -> bool:
        """Every workout completed and no unplanned run. Unplanned walks or strength don't count."""
        return all(o.status == "completed" for o in self.outcomes) and not any(
            a["sport_type"] in RUN_SPORT_TYPES for a in self.extras
        )


def _target(row: dict) -> tuple[str, float] | None:
    """What a workout is measured on: ("minutes", n), ("distance_km", n), or None."""
    minutes = planned_minutes(row)
    if minutes:
        return "minutes", minutes
    if row.get("planned_distance_km"):
        return "distance_km", row["planned_distance_km"]
    return None


def compare_day(
    planned: list[dict], activities: list[CompletedActivity], linked: dict[str, str]
) -> DayComparison:
    """One outcome per planned workout (same order as `planned`), plus the unlinked activities.

    `linked` maps a Cadence calendar entry name to the activity id COROS tied to it.
    """
    by_id = {str(a["activity_id"]): a for a in activities}
    used: set[str] = set()
    outcomes = []
    for row in planned:
        outcome = WorkoutOutcome(row["id"], row["title"], "missed", None, planned_minutes(row), None)
        activity_id = linked.get(row.get("coros_name") or "")
        if activity_id in by_id and activity_id not in used:
            used.add(activity_id)
            activity = by_id[activity_id]
            target = _target(row)
            if target:
                key, goal = target
                done = (activity[key] or 0) >= COMPLETE_SHARE * goal
            else:
                done = True
            outcome.status = "completed" if done else "partial"
            outcome.activity_id, outcome.actual_min = activity["activity_id"], activity["minutes"]
        outcomes.append(outcome)
    return DayComparison(outcomes, [a for a in activities if str(a["activity_id"]) not in used])


def needs_planner(comparison: DayComparison, today: date) -> bool:
    """True on Sundays (the weekly review) and whenever the day didn't go to plan."""
    return today.weekday() == 6 or not comparison.all_matched
