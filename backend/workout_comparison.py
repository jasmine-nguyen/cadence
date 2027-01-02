"""Today's planned workouts vs completed COROS activities.

Each planned workout gets the activity COROS linked to it: when a run is started from a calendar
entry on the watch, COROS stores the finished activity's id on that entry (`labelId`). The entry is
joined to the database row by `coros_name`. Never by length or activity name. An activity already
saved on a workout stays with it. Each activity pairs with at most one workout (first row in
`planned` order wins); unpaired activities are extras. A walk or hike (WALK_SPORT_TYPES) never pairs with a run
row, even when COROS linked it: it's an extra, saved apart as a watch walk (`walks`). A
workout never synced to the watch (no `coros_name`) can't be linked, so it reads missed.

A walk she added (a `walk` row) goes to the watch as a run workout, as COROS can't plan walks, so its recording
comes back as a run (or a walk, if she changed it in COROS): it pairs with an activity of either sport, but only
the one saved on it or linked to its entry, never by day or length. Once paired it isn't an extra, so it's never
an unplanned run.

A workout is `full` (done in full) when the activity reaches COMPLETE_SHARE of its planned minutes (or,
with no minutes, its planned distance), `partial` below that, `missed` with no activity.

A run she added herself (`plan_id` NULL) is a one-off: its outcome is saved like any other.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from backend.coros_client import CompletedActivity
from backend.planned_workouts import COMPLETE_SHARE, planned_minutes

RUN_SPORT_TYPES = frozenset({100, 101, 102, 103})  # Running, Indoor, Trail, Track
WALK_SPORT_TYPES = frozenset({104, 900})  # Hiking, Walking


@dataclass
class WorkoutOutcome:
    workout_id: str
    title: str
    status: str  # "full" | "partial" | "missed"
    activity_id: str | None
    planned_min: float | None
    actual_min: int | None
    activity: CompletedActivity | None  # the paired activity, for its saved actuals
    ad_hoc: bool = False  # a run or walk she added, outside the plan


@dataclass
class DayComparison:
    outcomes: list[WorkoutOutcome]  # runs only
    extras: list[CompletedActivity]  # every unmatched activity, for reporting
    added_walks: list[WorkoutOutcome] = field(default_factory=list)  # walks she added: never running, no splits

    @property
    def unplanned_runs(self) -> list[CompletedActivity]:
        """Extras that are runs (any RUN_SPORT_TYPES). Walks and strength aren't."""
        return [a for a in self.extras if a["sport_type"] in RUN_SPORT_TYPES]

    @property
    def walks(self) -> list[CompletedActivity]:
        """Extras that are walks or hikes (WALK_SPORT_TYPES), saved as watch walks, never as runs."""
        return [a for a in self.extras if a["sport_type"] in WALK_SPORT_TYPES]

    def only(self, keep: Callable[[WorkoutOutcome], bool]) -> "DayComparison":
        """The outcomes and added walks `keep` accepts, with no extras."""
        return DayComparison([o for o in self.outcomes if keep(o)], [], [o for o in self.added_walks if keep(o)])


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
    """One outcome per planned workout (same order as `planned`; her added walks apart, in `added_walks`), plus the
    unpaired activities.

    `linked` maps a Cadence calendar entry name to the activity id COROS tied to it. An activity
    already saved on a workout (`coros_activity_id`, from an earlier run) stays with it, ahead of
    any link; the other workouts then pair by link.
    """
    by_id = {str(a["activity_id"]): a for a in activities}

    def can_pair(row: dict, activity_id) -> bool:
        activity = by_id.get(activity_id)
        if activity is None:
            return False
        if row.get("type") == "walk":
            return activity["sport_type"] in RUN_SPORT_TYPES | WALK_SPORT_TYPES
        return activity["sport_type"] not in WALK_SPORT_TYPES

    paired: dict[str, str] = {}  # workout id → activity id
    for row in planned:
        saved = row.get("coros_activity_id")  # TEXT UNIQUE: a string or None, never on two rows
        if can_pair(row, saved):
            paired[row["id"]] = saved
    for row in planned:
        activity_id = linked.get(row.get("coros_name") or "")
        if row["id"] not in paired and can_pair(row, activity_id) and activity_id not in paired.values():
            paired[row["id"]] = activity_id

    outcomes, added_walks = [], []
    for row in planned:
        outcome = WorkoutOutcome(row["id"], row["title"], "missed", None, planned_minutes(row), None, None,
                                 ad_hoc=row.get("plan_id") is None)
        if row["id"] in paired:
            activity = by_id[paired[row["id"]]]
            target = _target(row)
            if target:
                key, goal = target
                done = (activity[key] or 0) >= COMPLETE_SHARE * goal
            else:
                done = True
            outcome.status = "full" if done else "partial"
            outcome.activity_id, outcome.actual_min = activity["activity_id"], activity["minutes"]
            outcome.activity = activity
        (added_walks if row.get("type") == "walk" else outcomes).append(outcome)
    used = set(paired.values())
    return DayComparison(outcomes, [a for a in activities if str(a["activity_id"]) not in used], added_walks)


def compare_day_with_coros(coros, planned: list[dict], day: date) -> DayComparison:
    """`compare_day` for `day` with its COROS activities and the Cadence entries COROS linked to them (one sign-in
    for both reads, on the `CorosSession` given)."""
    return compare_day(planned, coros.list_activities(day), coros.list_linked_activity_ids(day))

