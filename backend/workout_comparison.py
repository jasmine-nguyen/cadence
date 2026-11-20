"""Today's planned workouts vs completed COROS activities.

Each planned workout is paired with at most one activity of a matching sport, longest planned
workout first. It takes the closest of the activities that reach COMPLETE_SHARE of its planned
minutes (or distance), or the closest overall when none does. Activity names are never used, so
Runna's names don't matter. Leftover activities are extras.

A workout is `completed` when the activity reaches COMPLETE_SHARE of its planned minutes (or,
with no minutes, its planned distance), `partial` below that, `missed` with no activity.
"""

from dataclasses import dataclass
from datetime import date

from backend.coros_client import CompletedActivity
from backend.planned_workouts import planned_minutes

RUN_SPORT_TYPES = frozenset({100, 102, 103})  # Running, Trail, Track
WALK_SPORT_TYPES = frozenset({900, 104})  # Walking, Hiking
# The calendar sync sends every workout to the watch as a run, so a walk started there is saved as one.
SPORTS_BY_WORKOUT_TYPE = {"run": RUN_SPORT_TYPES, "long": RUN_SPORT_TYPES, "walk": WALK_SPORT_TYPES | RUN_SPORT_TYPES}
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


def _meets_target(activity: CompletedActivity, target: tuple[str, float]) -> bool:
    key, goal = target
    return (activity[key] or 0) >= COMPLETE_SHARE * goal


def compare_day(planned: list[dict], activities: list[CompletedActivity]) -> DayComparison:
    """One outcome per planned workout (same order as `planned`), plus the unmatched activities."""
    unmatched = list(activities)
    outcomes: dict[str, WorkoutOutcome] = {}
    for row in sorted(planned, key=lambda r: planned_minutes(r) or 0, reverse=True):
        target = _target(row)
        sports = SPORTS_BY_WORKOUT_TYPE.get(row["type"], RUN_SPORT_TYPES)
        candidates = [a for a in unmatched if a["sport_type"] in sports]
        outcome = WorkoutOutcome(row["id"], row["title"], "missed", None, planned_minutes(row), None)
        if candidates:
            if target:
                key, goal = target
                activity = min(candidates, key=lambda a: (not _meets_target(a, target), abs((a[key] or 0) - goal)))
                done = _meets_target(activity, target)
            else:
                activity, done = candidates[0], True
            unmatched.remove(activity)
            outcome.status = "completed" if done else "partial"
            outcome.activity_id, outcome.actual_min = activity["activity_id"], activity["minutes"]
        outcomes[row["id"]] = outcome
    return DayComparison([outcomes[row["id"]] for row in planned], unmatched)


def needs_planner(comparison: DayComparison, today: date) -> bool:
    """True on Sundays (the weekly review) and whenever the day didn't go to plan."""
    return today.weekday() == 6 or not comparison.all_matched
