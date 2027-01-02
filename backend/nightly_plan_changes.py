"""The nightly check's plain-code plan changes, before the Sunday coach and the COROS sync: no Claude (ADR-009).

Tonight's eases (`plan_easing`: poor recovery, her cycle's easing window, today's run skipped as not up to it or
injured, something hurting (said with a run's feedback), and on a night before her first run back from a resume after a long break (`read_return_from_break`), the
first week back held to the longest run of the plan week before the break), and the hold after an unplanned run
that takes the plan week's running over its planned level (`_held_runs`: the rest of the week held back to it) are
saved as one 'nightly' adjustment with no AI (`used_ai` 0), all or nothing: kind 'period' when her cycle is the only
reason, else 'fatigue'. Its reason and the changed runs' WHY TODAY are neutral, never the reason; each eased run's
reasons are saved beside it for the app only (`workouts.ease_reasons`, `plan_easing.ease_reasons`). A run done only
partly changes nothing. Then today's missed or skipped plan session (`handle_missed_run`): the week shifted back a
day up to the next rest day, or let go, as it always is on a night that eases or holds runs or while something hurts,
so a shift never shares a night with another change (the move's kind, 'missed' or 'skip', is how a week's level spots
its copy: `level_rows`). On a Sunday, when the coach is asked, it handles today's run instead. Last, each planned leg
day in the days poor recovery, her cycle, a not-up-to-it or injury skip or something hurting keep easy, not yet sent
to the GM2, becomes upper body and core (a copy of the plan's workout) or, with none to copy, is taken off
(`_swap_leg_days`, no adjustment row); sent and done days stay.

The first week back is eased once per resume: marked handled (`mark_break_eased`) once saved, or when nothing in
it needs changing. A rerun the same night saves nothing again (the guard, and the eased runs are already easy). Lines are print-safe:
counts and dates only, never a reason or health data.
"""

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

from backend.db import Database
from backend.missed_run_moves import MissedRunOutcome, handle_missed_run
from backend.plan_adjustment import nightly_adjusted_tonight, nightly_not_adjusted_guard
from backend.hold_week import hold_caps, hold_to_level
from backend.plan_easing import (
    EASED_WHY_TODAY, SHORTENED_WHY_TODAY, break_window, ease_reasons, ease_rule, ease_windows, eased_run,
    leg_day_swap_days, swaps_leg_day,
)
from backend.plan_pause import mark_break_eased, read_return_from_break
from backend.planned_workouts import (
    DONE_STATUS, PLANNED_STATUS, parse_steps, plan_week_start, read_active_plan, read_ad_hoc_workouts,
    read_plan_workouts, read_week_level,
    save_replaced_rows, whole_minutes, with_steps,
)
from backend.strength_days import (
    LEG_DAY_SWAPPED_WHY_TODAY, leg_day_off_statement, strength_days_statement, upper_core_copy_sql,
)
from backend.strength_pushes import removal_line
from backend.user_time_zone import utc_stamp
from backend.workout_comparison import DayComparison
from backend.workout_feedback import read_pain_ease_until
from backend.workout_steps import heart_rate_bands, read_heart_rate, round_minutes

_BREAK_EASED_LINE = "run_nightly: back after a long break, the first week back eased"
_CHANGED_MEANWHILE_LINE = "run_nightly: the plan changed meanwhile (another change saved first); nothing saved"


@dataclass
class NightlyPlanChanges:
    lines: list[str] = field(default_factory=list)  # print-safe
    changes: int | None = None  # runs saved changed (eased, or the one moved); None when nothing saved
    eased_until: date | None = None  # after a not-up-to-it or injury skip, pain or a long break: the coach keeps
    # these days easy too


def apply_nightly_plan_changes(database: Database, user_id: str, today: date, comparison: DayComparison,
                               skipped: list[dict], recovery: dict | None, cycle: dict | None, now: datetime,
                               dry_run: bool = False, missed_run: bool = True) -> NightlyPlanChanges:
    """Tonight's plain-code changes on her active plan (module docstring). `skipped`: today's skipped rows with their
    `skip_reason`; `recovery` and `cycle`: the coach's summaries; `missed_run`: handle today's missed or skipped run
    (False when the coach is asked tonight). With `dry_run`, decides and saves nothing ("would …" lines)."""
    result = NightlyPlanChanges()
    plan = read_active_plan(database, user_id)
    windows = {} if plan is None else ease_windows(
        today, recovery, cycle, [row["skip_reason"] for row in skipped if row["plan_id"] == plan["id"]],
        read_pain_ease_until(database, user_id))
    back = None if plan is None else read_return_from_break(database, user_id, today, plan)
    if back is not None:
        windows["break"] = break_window(date.fromisoformat(back["first_run_back"]),
                                        _week_before_break(database, user_id, plan, back))
    eases = _eases(database, user_id, plan, today, windows) if windows else []
    held = (_held_runs(database, user_id, plan, today, comparison, {row["id"]: row for row in eases})
            if plan is not None and comparison.unplanned_runs else [])
    changed = _merged(eases, held)
    kept_easy_until = [windows[name]["last_day"] for name in ("skip", "pain", "break") if name in windows]
    result.eased_until = max(kept_easy_until, default=None)
    if back is not None and dry_run:
        result.lines.append("run_nightly: back after a long break, would ease the first week back")
    saved = not changed  # with nothing to change, the first week back is already easy and within the cap
    if changed and dry_run:
        result.lines += _change_lines(eases, held, "would ease", "would hold")
    elif changed:
        kind = "period" if set(windows) == {"cycle"} and not held else "fatigue"
        reason = EASED_WHY_TODAY if eases else SHORTENED_WHY_TODAY
        saved = save_replaced_rows(database, changed, user_id, plan["id"], kind, reason, utc_stamp(now),
                                   source="nightly", guards=(nightly_not_adjusted_guard(user_id, now),))
        if saved:
            result.lines += _change_lines(eases, held, "eased", "held")
            result.changes = len(changed)
        elif nightly_adjusted_tonight(database, user_id, now):  # the guard rolled it back: a rerun
            result.lines.append("run_nightly: already adjusted tonight, nothing eased")
        else:
            result.lines.append(_CHANGED_MEANWHILE_LINE)
    if back is not None and saved and not dry_run:
        mark_break_eased(database, back["resume_id"], now)
        result.lines.append(_BREAK_EASED_LINE)
    if missed_run:
        outcome = handle_missed_run(database, user_id, today, comparison, skipped, recovery, cycle, now,
                                    dry_run=dry_run, easing_tonight=bool(changed) or "pain" in windows, plan=plan)
        result.lines.append(_missed_run_line(outcome, today, dry_run))
        if outcome.action == "moved" and not dry_run:
            result.changes = 1
    if plan is not None:
        result.lines += _swap_leg_days(database, user_id, plan, today, windows, dry_run)
    return result


def _swap_leg_days(database: Database, user_id: str, plan: dict, today: date, windows: dict,
                   dry_run: bool) -> list[str]:
    """Each planned leg day in tonight's leg-day swap days (`leg_day_swap_days`) not yet sent to the GM2 becomes
    upper body and core with a copy of the plan's workout, or is taken off with none to copy
    (`leg_day_off_statement`): no coach call. Read after the missed-run shift, so a slid leg day counts. Lines are
    counts only."""
    days = leg_day_swap_days(today, windows)
    if days is None:
        return []
    first, last = days[0].isoformat(), days[1].isoformat()
    rows, [copy], sent = database.read_many([
        strength_days_statement(user_id, plan["id"], first, last, statuses=(PLANNED_STATUS,)),
        (f"SELECT {upper_core_copy_sql('?')} AS has_upper_copy", (plan["id"],)),
        ("SELECT scheduled_date FROM strength_push_history WHERE user_id = ? AND scheduled_date BETWEEN ? AND ?",
         (user_id, first, last)),
    ])
    sent_days = {row["scheduled_date"] for row in sent}
    legs = [row for row in rows if row["session_type"] == "legs" and row["scheduled_date"] not in sent_days
            and swaps_leg_day(date.fromisoformat(row["scheduled_date"]), today, windows)]
    if not legs:
        return []
    has_copy = bool(copy["has_upper_copy"])
    if dry_run:
        return [f"run_nightly: would change {len(legs)} leg day(s) to upper body & core" if has_copy
                else f"run_nightly: would take {len(legs)} leg day(s) off"]
    database.batch([leg_day_off_statement(row["id"], has_copy, LEG_DAY_SWAPPED_WHY_TODAY) for row in legs])
    return [f"run_nightly: {len(legs)} leg day(s) changed to upper body & core" if has_copy
            else f"run_nightly: {len(legs)} leg day(s) taken off"]


def _week_before_break(database: Database, user_id: str, plan: dict, back: dict) -> dict:
    """The level (`read_week_level`) of the plan week before the one her break started in: the day after her last
    done run (`days_off` before the first run back; the plan's start without one, so the level's fallback)."""
    first_day_off = date.fromisoformat(back["first_run_back"]) - timedelta(days=back["days_off"] - 1)
    week_before = plan_week_start(date.fromisoformat(plan["start_date"]), first_day_off) - timedelta(weeks=1)
    return read_week_level(database, user_id, plan, week_before)


def _eases(database: Database, user_id: str, plan: dict, today: date, windows: dict) -> list[dict]:
    """The plan's still-planned runs `windows` ease, each as its eased row (`eased_run`), by date."""
    start = date.fromisoformat(plan["start_date"])
    last_day = max(window["last_day"] for window in windows.values())
    first_week = plan_week_start(start, today + timedelta(days=1))
    rows = read_plan_workouts(database, user_id, plan["id"], first_week.isoformat(),
                              (plan_week_start(start, last_day) + timedelta(days=6)).isoformat())
    to_ease = [(row, rule) for row in rows if (rule := ease_rule(row, today, windows)) is not None]
    if not to_ease:
        return []
    bands = heart_rate_bands(read_heart_rate(database, user_id))
    eases = []
    for row, (convert, cap) in to_ease:
        week_start = plan_week_start(start, date.fromisoformat(row["scheduled_date"]))
        week = (week_start.isoformat(), (week_start + timedelta(days=6)).isoformat())
        eased = eased_run(row, [other for other in rows if week[0] <= other["scheduled_date"] <= week[1]], bands,
                          convert, cap, ease_reasons(row, today, windows))
        if eased is not None:
            eases.append(eased)
    return eases


def _held_runs(database: Database, user_id: str, plan: dict, today: date, comparison: DayComparison,
               eased: dict[str, dict]) -> list[dict]:
    """After an unplanned run today: when her running this plan week (`_week_running` and the runs still to come) is
    over its planned level (`hold_caps`: every plan run at its planned length, a moved one once), the week's
    still-planned plan runs from tomorrow (as tonight eases them, `eased`) held so the week lands back on its level
    (`hold_to_level`, at their shortest when it can't), each as its shortened row. Else []."""
    start = date.fromisoformat(plan["start_date"])
    if today < start:
        return []
    week_start = plan_week_start(start, today)
    first, last = week_start.isoformat(), (week_start + timedelta(days=6)).isoformat()
    rows = read_plan_workouts(database, user_id, plan["id"], first, last, with_moved_copy=True)
    level, cap_run = hold_caps(rows)
    ahead = [eased.get(row["id"], row) for row in rows
             if row["status"] == "planned" and row["scheduled_date"] > today.isoformat()]
    so_far = _week_running(database, user_id, rows, first, today, comparison)
    if so_far + sum(whole_minutes(row).running for row in ahead) <= level:
        return []
    shortened = hold_to_level(ahead, {row["id"] for row in ahead}, level - so_far, cap_run, keep_closest=True)
    return [{**with_steps(row, steps), **({} if row["id"] in eased  # held only: a neutral line and no reasons
                                          else {"why_today": SHORTENED_WHY_TODAY, "ease_reasons": None})}
            for row in ahead if (steps := shortened.get(row["id"])) is not None]


def _week_running(database: Database, user_id: str, rows: list[dict], first: str, today: date,
                  comparison: DayComparison) -> int:
    """Her running this plan week up to today, in whole minutes: each done or still-planned plan run up to today and
    each done run she added at its planned running minutes (walks and pauses left out), each done one-off before
    today at its time, and today's unplanned runs (`comparison`, saved or not) at theirs."""
    day = today.isoformat()
    running = sum(whole_minutes(row).running for row in rows
                  if row["status"] in (DONE_STATUS, PLANNED_STATUS) and row["scheduled_date"] <= day)
    for row in read_ad_hoc_workouts(database, user_id, first, day):
        if row["status"] != DONE_STATUS:
            continue
        if parse_steps(row["steps_json"]) is not None:  # a run she added
            running += whole_minutes(row).running
        elif row["scheduled_date"] < day:  # a one-off: today's come from `comparison`
            running += round_minutes((row["actual_duration_seconds"] or 0) / 60)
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


def _missed_run_line(outcome: MissedRunOutcome, today: date, dry_run: bool) -> str:
    """Today's missed or skipped session's one line: never the skip reason, recovery or cycle, so a let-go line
    doesn't say why. A shifted strength day already sent to the GM2 for today is named for removal."""
    if outcome.action == "changed_meanwhile":
        return _CHANGED_MEANWHILE_LINE
    status, to_date, after = outcome.status, outcome.to_date, f"{outcome.shifted} after it a day later"
    real, practice_line = {
        "none": ("everything matches", "everything matches"),
        "already_adjusted": ("already adjusted tonight", "already adjusted tonight"),
        "let_go": (f"{status} session let go", f"would let the {status} session go"),
        "no_day": (f"{status} session can't shift this week, let go",
                   f"{status} session can't shift this week, would let it go"),
        "moved": (f"{status} session moved {today} → {to_date}, {after}",
                  f"{status} session would move {today} → {to_date}, {after}"),
    }[outcome.action]
    line = f"run_nightly: {practice_line if dry_run else real}, no planner call"
    if outcome.sent_strength:
        line += f"; {removal_line(outcome.sent_strength)}"
    return line
