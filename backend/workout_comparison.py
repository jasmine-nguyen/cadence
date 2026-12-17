"""Today's planned workouts vs completed COROS activities.

Each planned workout gets the activity COROS linked to it: when a run is started from a calendar
entry on the watch, COROS stores the finished activity's id on that entry (`labelId`). The entry is
joined to the database row by `coros_name`. Never by length or activity name. An activity already
saved on a workout stays with it. Each activity pairs with at most one workout (first row in
`planned` order wins); unpaired activities are extras. A
workout never synced to the watch (no `coros_name`) can't be linked, so it reads missed.

A workout is `completed` when the activity reaches COMPLETE_SHARE of its planned minutes (or,
with no minutes, its planned distance), `partial` below that, `missed` with no activity.

A run she added herself (`plan_id` NULL) is a one-off: its outcome is saved like any other, but a
missed or partial one doesn't make the day go off plan, so it never wakes the planner. A missed plan run doesn't
either: the nightly check handles it in plain code (`missed_run_moves`); a partial one or an unplanned run does.
"""

from dataclasses import dataclass
from datetime import date

from backend.coros_client import CompletedActivity
from backend.planned_workouts import COMPLETE_SHARE, planned_minutes

RUN_SPORT_TYPES = frozenset({100, 101, 102, 103})  # Running, Indoor, Trail, Track


@dataclass
class WorkoutOutcome:
    workout_id: str
    title: str
    status: str  # "completed" | "partial" | "missed"
    activity_id: str | None
    planned_min: float | None
    actual_min: int | None
    activity: CompletedActivity | None  # the paired activity, for its saved actuals
    ad_hoc: bool = False  # a run she added, outside the plan


@dataclass
class DayComparison:
    outcomes: list[WorkoutOutcome]
    extras: list[CompletedActivity]  # every unmatched activity, for reporting

    @property
    def unplanned_runs(self) -> list[CompletedActivity]:
        """Extras that are runs (any RUN_SPORT_TYPES). Walks and strength aren't."""
        return [a for a in self.extras if a["sport_type"] in RUN_SPORT_TYPES]

    @property
    def off_plan_beyond_misses(self) -> bool:
        """A plan workout done only partly, or an unplanned run. Misses (plain code handles them), runs she added,
        and unplanned walks or strength don't count."""
        return any(o.status == "partial" and not o.ad_hoc for o in self.outcomes) or bool(self.unplanned_runs)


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
    """One outcome per planned workout (same order as `planned`), plus the unpaired activities.

    `linked` maps a Cadence calendar entry name to the activity id COROS tied to it. An activity
    already saved on a workout (`coros_activity_id`, from an earlier run) stays with it, ahead of
    any link; the other workouts then pair by link.
    """
    by_id = {str(a["activity_id"]): a for a in activities}
    paired: dict[str, str] = {}  # workout id → activity id
    for row in planned:
        saved = row.get("coros_activity_id")  # TEXT UNIQUE: a string or None, never on two rows
        if saved in by_id:
            paired[row["id"]] = saved
    for row in planned:
        activity_id = linked.get(row.get("coros_name") or "")
        if row["id"] not in paired and activity_id in by_id and activity_id not in paired.values():
            paired[row["id"]] = activity_id

    outcomes = []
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
            outcome.status = "completed" if done else "partial"
            outcome.activity_id, outcome.actual_min = activity["activity_id"], activity["minutes"]
            outcome.activity = activity
        outcomes.append(outcome)
    used = set(paired.values())
    return DayComparison(outcomes, [a for a in activities if str(a["activity_id"]) not in used])


def compare_day_with_coros(coros, planned: list[dict], day: date) -> DayComparison:
    """`compare_day` for `day` with its COROS activities and the Cadence entries COROS linked to them (one sign-in
    for both reads, on the `CorosSession` given)."""
    return compare_day(planned, coros.list_activities(day), coros.list_linked_activity_ids(day))


def needs_planner(comparison: DayComparison, today: date, poor_recovery: bool = False,
                  period_ease: bool = False) -> bool:
    """True on Sundays (the weekly review), when a plan run was done only partly or she ran outside the plan,
    with poor recovery and something to ease in the coming days (`poor_recovery_needs_coach`), and around her period
    with a hard session or benchmark in the coming days (`cycle_needs_coach`). A missed or skipped run alone never
    is: the nightly check handles it in plain code (`missed_run_moves`)."""
    return today.weekday() == 6 or comparison.off_plan_beyond_misses or poor_recovery or period_ease
