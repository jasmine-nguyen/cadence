"""A plan week's rules for a run moved within it, checked in plain code (no AI): the app's move
(`workout_reschedule`) and the nightly check's move of a missed key run (`missed_run_moves`).

The week's planned and done runs and the plan's strength days count, plus two days either side (`RULE_REACH_DAYS`):
no run on a strength day or next to a leg day, no hard days back to back, no three runs in a row, a rest day kept,
the plan's weekly split (`plan_validation.check_reschedule`). Only rules the change newly breaks count.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta

from backend.db import Database
from backend.plan_validation import RULE_REACH_DAYS, check_reschedule
from backend.planned_workouts import plan_week, plan_week_start, read_held_workouts
from backend.strength_days import strength_rule_items
from backend.weekly_split import WeeklySplit, first_week_split


@dataclass
class WeekRules:
    """A plan week's rule inputs, read once (`read_week_rules`), so several candidate changes are checked in memory.

    `held`: the week's planned and done runs, plus two days either side (three runs in a row and leg days across the
    edges); `strength`: the plan's strength days over the same days as the week rules' items (what a coach save's
    `strength_clash_guard` sees); `split`: the plan's weekly split; `first_day`: the plan's first day (a mid-week
    start holds its short week 1 to `weekly_split.first_week_split`)."""
    start: date
    held: list[dict]
    strength: list[dict]
    split: WeeklySplit | None
    first_day: date

    def broken_by_moves(self, moves: dict[str, date]) -> str | None:
        """The code of the first week rule moving held runs (`moves`: workout id → new day) newly breaks, or None."""
        return self._first_broken(moves, [])

    def broken_by_added_run(self, row: dict, day: date) -> str | None:
        """The code of the first week rule adding `row` (with `session_type` and `title`) on `day` newly breaks, or
        None: e.g. a missed run the nightly check moves (the held runs leave out missed and skipped rows)."""
        return self._first_broken({}, [(row, day)])

    def _first_broken(self, moves: dict[str, date], added: list[tuple[dict, date]]) -> str | None:
        def item(row: dict, day: date) -> dict:
            return {"date": day.isoformat(), "week": plan_week(self.start, day), "session_type": row["session_type"],
                    "title": row["title"] or ""}

        def items(moved: dict[str, date]) -> list[dict]:
            return [item(row, moved.get(row["id"], date.fromisoformat(row["scheduled_date"])))
                    for row in self.held] + self.strength

        after = items(moves) + [item(row, day) for row, day in added]
        week1 = first_week_split(self.split, self.first_day) if self.split else None
        broken = check_reschedule(items({}), after, self.split, week1)
        return broken[0][0] if broken else None


def read_week_rules(database: Database, user_id: str, plan_id: str, start: date, origin: date,
                    split: WeeklySplit | None, first_day: date, exclude_ids: Collection[str] = ()) -> WeekRules:
    """The week rules' inputs for `origin`'s plan week, with the plan's `split` (the caller has it or reads it) and
    `first_day` (a mid-week start's short week 1 holds its own share).
    `exclude_ids` leaves held runs out of both weeks (a practice night's missed run, not saved missed yet, which the
    check adds back as moved)."""
    monday = plan_week_start(start, origin)
    first = (monday - timedelta(days=RULE_REACH_DAYS)).isoformat()
    last = (monday + timedelta(days=6 + RULE_REACH_DAYS)).isoformat()
    held = [row for row in read_held_workouts(database, user_id, first, last) if row["id"] not in exclude_ids]
    return WeekRules(start, held, strength_rule_items(database, user_id, plan_id, start, first, last), split,
                     first_day)
