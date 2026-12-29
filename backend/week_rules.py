"""A plan week's rules for sessions moved within it, checked in plain code (no AI): the app's move of a run
(`workout_reschedule`) and the nightly check's shift of the week back a day after a missed session, strength days
included (`missed_run_moves`).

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
    `strength_clash_guard` sees); `split`: the plan's weekly split; `week1_split`: week 1's (`first_week_split`: a
    mid-week start's short week 1 holds its own share)."""
    start: date
    held: list[dict]
    strength: list[dict]
    split: WeeklySplit | None
    week1_split: WeeklySplit | None

    def broken_by_moves(self, moves: dict[str, date],
                        added: Collection[tuple[dict, date]] = ()) -> str | None:
        """The code of the first week rule newly broken by moving held runs or strength days (`moves`: workout id →
        new day) and adding each `(row, day)` in `added` (a row with `session_type` and `title`, or a strength row
        with `type` 'strength': e.g. a missed or skipped session the nightly check moves, as the held runs and strength
        items leave out missed and skipped rows), or None."""
        def item(row: dict, day: date) -> dict:
            strength = row.get("type") == "strength"
            return {"date": day.isoformat(), "week": plan_week(self.start, day),
                    "session_type": "strength" if strength else row["session_type"], "title": row["title"] or ""}

        def items(moved: dict[str, date]) -> list[dict]:
            return ([item(row, moved.get(row["id"], date.fromisoformat(row["scheduled_date"]))) for row in self.held]
                    + [dict(strength, date=moved[strength["id"]].isoformat(),
                            week=plan_week(self.start, moved[strength["id"]]))
                       if strength.get("id") in moved else strength for strength in self.strength])

        after = items(moves) + [item(row, day) for row, day in added]
        broken = check_reschedule(items({}), after, self.split, self.week1_split)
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
    return WeekRules(start, held, strength_rule_items(database, user_id, plan_id, start, first, last, with_ids=True),
                     split,
                     first_week_split(split, first_day) if split else None)
