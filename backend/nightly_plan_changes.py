"""The nightly check's plain-code plan changes, before the coach and the COROS sync: no Claude (ADR-009).

Tonight's eases (`plan_easing`: poor recovery, her cycle's easing window, today's run skipped as not up to it or
injured, and on a night before her first run back from a resume after a long break (`read_return_from_break`), the
first week back held to the longest run of the plan week before the break), and the hold after an unplanned run
that takes the plan week's running over its planned level (`_held_runs`: the rest of the week held back to it) are
saved as one 'nightly' adjustment with no AI (`used_ai` 0), all or nothing: kind 'period' when her cycle is the only
reason, else 'fatigue'. Its reason and the changed runs' WHY TODAY are neutral, never the reason. A run done only
partly changes nothing. Then today's missed or skipped plan run (`handle_missed_run`): let go on a night that eases
or holds runs, so a move never shares a night with another change (a move's kind, 'missed' or 'skip', is how a
week's level spots its copy: `level_rows`). On a Sunday, when the coach is asked, it handles today's run instead.

The first week back is eased once per resume: marked handled (`mark_break_eased`) once saved, or when nothing in
it needs changing. A rerun the same night saves nothing again (the guard, and the eased runs are already easy). Lines are print-safe:
counts and dates only, never a reason or health data.
"""

import json
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from backend.db import Database
from backend.missed_run_moves import MissedRunOutcome, handle_missed_run
from backend.plan_adjustment import nightly_adjusted_tonight, nightly_not_adjusted_guard
from backend.hold_week import hold_to_level
from backend.plan_easing import (
    EASED_WHY_TODAY, SHORTENED_WHY_TODAY, break_window, ease_rule, ease_windows, eased_run, needs_easing,
)
from backend.plan_generation_runs import utc_stamp
from backend.plan_pause import mark_break_eased, read_return_from_break
from backend.planned_workouts import (
    guarded_copy_insert, level_rows, parse_steps, plan_week_start, read_active_plan, read_ad_hoc_workouts,
    read_plan_workouts, read_week_baseline, replace_all_or_fail, save_app_change, step_minutes, week_level,
    whole_minutes,
)
from backend.workout_comparison import DayComparison
from backend.workout_steps import heart_rate_bands, read_heart_rate, round_minutes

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
    held = (_held_runs(database, user_id, plan, today, comparison, {row["id"]: row for row in eases})
            if plan is not None and comparison.unplanned_runs else [])
    changed = _merged(eases, held)
    kept_easy_until = [windows[name]["last_day"] for name in ("skip", "break") if name in windows]
    result.eased_until = max(kept_easy_until, default=None)
    if back is not None and dry_run:
        result.lines.append("run_nightly: back after a long break, would ease the first week back")
    if changed and dry_run:
        result.lines += _change_lines(eases, held, "would ease", "would hold")
    elif changed and nightly_adjusted_tonight(database, user_id, now):
        result.lines.append("run_nightly: already adjusted tonight, nothing eased")
    elif changed:
        kind = "period" if set(windows) == {"cycle"} and not held else "fatigue"
        reason = EASED_WHY_TODAY if eases else SHORTENED_WHY_TODAY
        if _save_changes(database, user_id, plan["id"], changed, kind, reason, now):
            result.lines += _change_lines(eases, held, "eased", "held")
            result.changes = len(changed)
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
                                    dry_run=dry_run, easing_tonight=bool(changed))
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


def _held_runs(database: Database, user_id: str, plan: dict, today: date, comparison: DayComparison,
               eased: dict[str, dict]) -> list[dict]:
    """After an unplanned run today: when her running this plan week (`_week_running` and the runs still to come) is
    over its planned level (`week_level`: every plan run at its planned length, a moved one once), the week's
    still-planned plan runs from tomorrow (as tonight eases them, `eased`) held so the week lands back on its level
    (`hold_to_level`, at their shortest when it can't), each as its shortened row. Else []."""
    start = date.fromisoformat(plan["start_date"])
    if today < start:
        return []
    week_start = plan_week_start(start, today)
    first, last = week_start.isoformat(), (week_start + timedelta(days=6)).isoformat()
    rows = read_plan_workouts(database, user_id, plan["id"], first, last)
    level = week_level(rows)["week_total_run_min"]
    ahead = [eased.get(row["id"], row) for row in rows
             if row["status"] == "planned" and row["scheduled_date"] > today.isoformat()]
    so_far = _week_running(database, user_id, rows, first, today, comparison)
    if so_far + sum(whole_minutes(row).running for row in ahead) <= level:
        return []
    cap_run = max((run.running for run in map(whole_minutes, level_rows(rows))), default=0)
    shortened = hold_to_level(ahead, {row["id"] for row in ahead}, level - so_far, cap_run, keep_closest=True)
    return [{**row, "steps_json": json.dumps(steps), "planned_duration_s": round(step_minutes(steps) * 60),
             "why_today": row["why_today"] if row["id"] in eased else SHORTENED_WHY_TODAY}
            for row in ahead if (steps := shortened.get(row["id"])) is not None]


def _week_running(database: Database, user_id: str, rows: list[dict], first: str, today: date,
                  comparison: DayComparison) -> int:
    """Her running this plan week up to today, in whole minutes: each done or still-planned plan run up to today and
    each done run she added at its planned running minutes (walks and pauses left out), each done one-off before
    today at its time, and today's unplanned runs (`comparison`, saved or not) at theirs."""
    day = today.isoformat()
    running = sum(whole_minutes(row).running for row in rows
                  if row["status"] in ("done", "planned") and row["scheduled_date"] <= day)
    for row in read_ad_hoc_workouts(database, user_id, first, day):
        if row["status"] != "done":
            continue
        if parse_steps(row["steps_json"]) is not None:  # a run she added
            running += whole_minutes(row).running
        elif row["scheduled_date"] < day:  # a one-off: today's come from `comparison`
            running += round_minutes((row["actual_duration_s"] or 0) / 60)
    return running + sum(round_minutes(run["minutes"] or 0) for run in comparison.unplanned_runs)


def _merged(eases: list[dict], held: list[dict]) -> list[dict]:
    """Tonight's changed rows, one per run (a held one over its ease), by date."""
    rows = {row["id"]: row for row in eases} | {row["id"]: row for row in held}
    return sorted(rows.values(), key=lambda row: row["scheduled_date"])


def _change_lines(eases: list[dict], held: list[dict], eased: str, holds: str) -> list[str]:
    """The night's print-safe lines for its eases and holds: counts only."""
    return ([f"run_nightly: {eased} {len(eases)} run(s) to easy runs"] if eases else []) + (
        [f"run_nightly: an unplanned run took the week over its level, {holds} {len(held)} run(s) to it"]
        if held else [])


def _save_changes(database: Database, user_id: str, plan_id: str, changed: list[dict], kind: str, reason: str,
                  now: datetime) -> bool:
    """Save tonight's changed runs as one nightly no-AI adjustment, all or nothing: whether it saved."""
    adjustment_id, created_at = str(uuid.uuid4()), utc_stamp(now)
    days = {row["id"]: row["scheduled_date"] for row in changed}
    statements = [
        nightly_not_adjusted_guard(user_id, now),
        *replace_all_or_fail(list(days), adjustment_id, user_id, plan_id, kind, reason, created_at,
                             source="nightly"),
        *[guarded_copy_insert(row, user_id, plan_id, adjustment_id, row["scheduled_date"], row["why_today"],
                              created_at) for row in changed],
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
