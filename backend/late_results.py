"""Yesterday's missed runs that reached COROS after last night's check (e.g. the watch synced late).

Each night compares yesterday's rows still `missed` (runs and walks she added, whatever became of their plan since)
with COROS again, by the same rule as any day: only the activity linked to the workout's own entry, never by day or
length. One found now is saved done with its actuals, like tonight's. An activity already saved on another row (a
one-off) stays there, and the workout stays missed. Yesterday only: a run later than that stays missed.
The daytime results check (`nightly.run_results_check`) does the same each hour, so it's usually fixed by morning.

Last night may have moved the missed run to today (`missed_run_moves`). Then today's copy is replaced in the same
save, so it's neither judged missed tonight nor moved again to be run twice. A copy she ran today too keeps its
result; one she skipped as not up to it, injured or with no reason stays skipped (the coach and the eases read it).
A copy moved or changed since, by her or the coach, stays: her edit wins, and nothing links it to its original. The
sessions the shift slid a day later stay where they are. Print-safe: counts only.
"""

from dataclasses import dataclass, field
from datetime import date

from backend.coros_client import CorosSession
from backend.db import Database
from backend.planned_workouts import RUNS_AND_WALKS_SQL, TOO_BUSY_SKIP_REASON
from backend.workout_comparison import DayComparison, compare_day_with_coros
from backend.workout_results import save_day_results

_MISSED_SQL = (
    "SELECT id, plan_id, type, title, session_type, steps_json, planned_duration_seconds, planned_distance_km,"
    " coros_name, status, coros_activity_id FROM workouts"
    f" WHERE user_id = ? AND scheduled_date = ? AND {RUNS_AND_WALKS_SQL} AND status = 'missed' ORDER BY created_at, id"
)
_OPEN_COPY_WHERE = "(status = 'planned' OR (status = 'skipped' AND skip_reason = ?))"
# The planned copy last night's shift put on today: the only nightly no-AI 'missed' adjustment's row there.
_MOVED_COPIES_SQL = (
    "SELECT id FROM workouts WHERE user_id = ? AND plan_id = ? AND scheduled_date = ? AND type = 'run'"
    f" AND {_OPEN_COPY_WHERE} AND adjustment_id IN (SELECT id FROM adjustments"
    " WHERE source = 'nightly' AND used_ai = 0 AND kind = 'missed')"
)


def read_missed_workouts(database: Database, user_id: str, day: date) -> list[dict]:
    """The runs and walks she added still `missed` on `day`, whatever became of their plan since."""
    return database.execute(_MISSED_SQL, (user_id, day.isoformat()))


@dataclass
class LateResults:
    comparison: DayComparison = field(default_factory=lambda: DayComparison([], []))  # the found ones only
    workouts: list[dict] = field(default_factory=list)  # yesterday's missed rows
    copy_ids: list[str] = field(default_factory=list)  # today's moved copies of the found ones, to replace

    def line(self, dry_run: bool) -> str | None:
        """The log line, or None with nothing found."""
        found = len(self.comparison.outcomes) + len(self.comparison.added_walks)
        if not found:
            return None
        copies = f", {len(self.copy_ids)} moved copy dropped" if self.copy_ids else ""
        return f"late result: {'would save' if dry_run else 'saved'} {found} done yesterday{copies}"


def find_late_results(database: Database, coros: CorosSession, user_id: str, yesterday: date, today: date,
                      today_comparison: DayComparison) -> LateResults:
    """Yesterday's missed workouts COROS has now (module docstring). Reads COROS only when one is missed. Saves
    nothing."""
    workouts = read_missed_workouts(database, user_id, yesterday)
    if not workouts:
        return LateResults()
    compared = compare_day_with_coros(coros, workouts, yesterday)

    def is_new(outcome) -> bool:
        return outcome.activity is not None and not database.execute(
            "SELECT id FROM workouts WHERE coros_activity_id = ?", (str(outcome.activity_id),))

    outcomes = [o for o in compared.outcomes if is_new(o)]
    found_ids = {o.workout_id for o in outcomes}
    done_today = {o.workout_id for o in today_comparison.outcomes if o.activity is not None}
    copies = [row["id"] for workout in workouts if workout["id"] in found_ids and workout["plan_id"] is not None
              for row in database.execute(_MOVED_COPIES_SQL, (user_id, workout["plan_id"], today.isoformat(),
                                                              TOO_BUSY_SKIP_REASON))]
    return LateResults(DayComparison(outcomes, [], [o for o in compared.added_walks if is_new(o)]), workouts,
                       [id_ for id_ in copies if id_ not in done_today])


def save_late_results(database: Database, user_id: str, late: LateResults, yesterday: date, splits: dict) -> None:
    """Save the found ones done and replace today's copies of them, all in one transaction."""
    save_day_results(database, user_id, late.comparison, yesterday, splits, extra_statements=[
        (f"UPDATE workouts SET status = 'replaced' WHERE id = ? AND user_id = ? AND {_OPEN_COPY_WHERE}",
         (id_, user_id, TOO_BUSY_SKIP_REASON)) for id_ in late.copy_ids])
