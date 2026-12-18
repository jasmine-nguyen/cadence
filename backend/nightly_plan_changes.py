"""The nightly check's plain-code plan changes, before the coach and the COROS sync: no Claude (ADR-009).

Tonight's eases (`plan_easing`: poor recovery, her cycle's easing window, today's run skipped as not up to it or
injured, and on a night before her first run back from a resume after a long break (`read_return_from_break`), the
first week back held to the longest run of the plan week before the break) are saved as one 'nightly' adjustment with no AI (`used_ai` 0), all or nothing: kind 'period' when her
cycle is the only reason, else 'fatigue'. Its reason and the eased runs' WHY TODAY are neutral, never the reason.
Then today's missed or skipped plan run (`handle_missed_run`): let go on a night that eases runs, so a move never
shares a night with an ease. On a night the coach is asked, the coach handles today's run instead.

The first week back is eased once per resume: marked handled (`mark_break_eased`) once saved, or when nothing in
it needs changing. A rerun the same night saves nothing again (the guard, and the eased runs are already easy). Lines are print-safe:
counts and dates only, never a reason or health data.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from backend.db import Database
from backend.missed_run_moves import MissedRunOutcome, handle_missed_run
from backend.plan_adjustment import nightly_adjusted_tonight, nightly_not_adjusted_guard
from backend.plan_easing import EASED_WHY_TODAY, break_window, ease_rule, ease_windows, eased_run, needs_easing
from backend.plan_generation_runs import utc_stamp
from backend.plan_pause import mark_break_eased, read_return_from_break
from backend.planned_workouts import (
    guarded_copy_insert, plan_week_start, read_active_plan, read_plan_workouts, read_week_baseline,
    replace_all_or_fail, save_app_change,
)
from backend.workout_comparison import DayComparison
from backend.workout_steps import heart_rate_bands, read_heart_rate

_BREAK_EASED_LINE = "run_nightly: back after a long break, the first week back eased"
_CHANGED_MEANWHILE_LINE = "run_nightly: the plan changed meanwhile (another change saved first); nothing saved"


@dataclass
class NightlyPlanChanges:
    lines: list[str] = field(default_factory=list)  # print-safe
    changes: int | None = None  # runs saved changed (eased, or the one moved); None when nothing saved
    eased_until: date | None = None  # after a not-up-to-it or injury skip or a long break: the coach keeps these
    # days easy too


def apply_nightly_plan_changes(database: Database, user_id: str, today: date, comparison: DayComparison,
                               skipped: list[dict], recovery: dict | None, cycle: dict | None, now: datetime,
                               dry_run: bool = False, missed_run: bool = True) -> NightlyPlanChanges:
    """Tonight's plain-code changes on her active plan (module docstring). `skipped`: today's skipped rows with their
    `skip_reason`; `recovery` and `cycle`: the coach's summaries; `missed_run`: handle today's missed or skipped run
    (False when the coach is asked tonight). With `dry_run`, decides and saves nothing ("would …" lines)."""
    result = NightlyPlanChanges()
    plan = read_active_plan(database, user_id)
    windows = {} if plan is None else ease_windows(
        today, recovery, cycle, [row["skip_reason"] for row in skipped if row["plan_id"] == plan["id"]])
    back = None if plan is None else read_return_from_break(database, user_id, today)
    if back is not None:
        windows["break"] = break_window(date.fromisoformat(back["first_run_back"]),
                                        _week_before_break(database, user_id, plan, back))
    eases = _eases(database, user_id, plan, today, windows) if windows else []
    held = [windows[name]["last_day"] for name in ("skip", "break") if name in windows]
    result.eased_until = max(held, default=None)
    if back is not None and dry_run:
        result.lines.append("run_nightly: back after a long break, would ease the first week back")
    if eases and dry_run:
        result.lines.append(f"run_nightly: would ease {len(eases)} run(s) to easy runs")
    elif eases and nightly_adjusted_tonight(database, user_id, now):
        result.lines.append("run_nightly: already adjusted tonight, nothing eased")
    elif eases:
        kind = "period" if set(windows) == {"cycle"} else "fatigue"
        if _save_eases(database, user_id, plan["id"], eases, kind, now):
            result.lines.append(f"run_nightly: eased {len(eases)} run(s) to easy runs")
            result.changes = len(eases)
            if back is not None:
                mark_break_eased(database, user_id, now)
                result.lines.append(_BREAK_EASED_LINE)
        else:
            result.lines.append(_CHANGED_MEANWHILE_LINE)
    elif back is not None and not dry_run:  # the first week back is already easy and within the cap
        mark_break_eased(database, user_id, now)
        result.lines.append(_BREAK_EASED_LINE)
    if missed_run:
        outcome = handle_missed_run(database, user_id, today, comparison, skipped, recovery, cycle, now,
                                    dry_run=dry_run, easing_tonight=bool(eases))
        result.lines.append(_missed_run_line(outcome, today, dry_run))
        if outcome.action == "moved" and not dry_run:
            result.changes = 1
    return result


def _week_before_break(database: Database, user_id: str, plan: dict, back: dict) -> dict:
    """The level (`read_week_baseline`) of the plan week before the one her break started in: the day after her last
    done run (`days_off` before the first run back; the plan's start without one, so the baseline's fallback)."""
    first_day_off = date.fromisoformat(back["first_run_back"]) - timedelta(days=back["days_off"] - 1)
    week_before = plan_week_start(date.fromisoformat(plan["start_date"]), first_day_off) - timedelta(weeks=1)
    return read_week_baseline(database, user_id, plan, week_before, date.fromisoformat(back["first_run_back"]))


def _eases(database: Database, user_id: str, plan: dict, today: date, windows: dict) -> list[dict]:
    """The plan's still-planned runs `windows` ease, each as its eased row (`eased_run`), by date."""
    start = date.fromisoformat(plan["start_date"])
    last_day = max(window["last_day"] for window in windows.values())
    first_week = plan_week_start(start, today + timedelta(days=1))
    rows = read_plan_workouts(database, user_id, plan["id"], first_week.isoformat(),
                              (plan_week_start(start, last_day) + timedelta(days=6)).isoformat())
    to_ease = [row for row in rows if needs_easing(row, today, windows)]
    if not to_ease:
        return []
    bands = heart_rate_bands(read_heart_rate(database, user_id))
    eases = []
    for row in to_ease:
        week_start = plan_week_start(start, date.fromisoformat(row["scheduled_date"]))
        week = (week_start.isoformat(), (week_start + timedelta(days=6)).isoformat())
        convert, cap = ease_rule(row, today, windows)
        eased = eased_run(row, [other for other in rows if week[0] <= other["scheduled_date"] <= week[1]], bands,
                          convert, cap)
        if eased is not None:
            eases.append(eased)
    return eases


def _save_eases(database: Database, user_id: str, plan_id: str, eases: list[dict], kind: str, now: datetime) -> bool:
    """Save the eased runs as one nightly no-AI adjustment, all or nothing: whether it saved."""
    adjustment_id, created_at = str(uuid.uuid4()), utc_stamp(now)
    days = {row["id"]: row["scheduled_date"] for row in eases}
    statements = [
        nightly_not_adjusted_guard(user_id, now),
        *replace_all_or_fail(list(days), adjustment_id, user_id, plan_id, kind, EASED_WHY_TODAY, created_at,
                             source="nightly"),
        *[guarded_copy_insert(row, user_id, plan_id, adjustment_id, row["scheduled_date"], row["why_today"],
                              created_at) for row in eases],
    ]
    return save_app_change(database, statements, adjustment_id, days)


def _missed_run_line(outcome: MissedRunOutcome, today: date, dry_run: bool) -> str:
    """Today's missed or skipped run's one line: never the skip reason, recovery or cycle, so a let-go line doesn't
    say why."""
    if outcome.action == "changed_meanwhile":
        return _CHANGED_MEANWHILE_LINE
    status, to_date = outcome.status, outcome.to_date
    real, practice_line = {
        "none": ("everything matches", "everything matches"),
        "already_adjusted": ("already adjusted tonight", "already adjusted tonight"),
        "let_go": (f"{status} run let go", f"would let the {status} run go"),
        "no_day": (f"{status} key run has no day left this week, let go",
                   f"{status} key run has no day left this week, would let it go"),
        "moved": (f"{status} key run moved {today} → {to_date}",
                  f"{status} key run would move {today} → {to_date}"),
    }[outcome.action]
    return f"run_nightly: {practice_line if dry_run else real}, no planner call"
