"""Which runs the nightly check eases in plain code, and how: no Claude (ADR-009).

A reason to ease opens a window of days from tomorrow, each with the sessions it eases: poor recovery
(`RECOVERY_EASY_DAYS`: hard sessions, the benchmark and long runs), her cycle's easing window (`CYCLE_EASY_DAYS`: hard
sessions and the benchmark), today's plan run skipped as not up to it or injured (`SKIP_EASE_DAYS`: the same), her
"Something hurts" with a run's feedback (as many days from the report: hard sessions, the benchmark and long runs), and
the first week back after a long break (`break_window`: the same, and every run held to a cap, `cap`).

An eased run stays on its day as an easy run: its run steps become "Easy run" steps with her easy heart-rate band
(none without her values), walks and repeats stay. It's never longer than planned, nor than its plan week's longest
easy run (long runs left out when easing a long run), in total and running seconds: the longest 15-second trim of
its run steps that fits, else fewer rounds of its repeats (then trimmed too), else the shortest of those. A run the
break window holds only by its cap (an easy or long run too long) keeps its session type and is only shortened, its
title made plain ("Walk-run" or "Easy run") as the old one may name its rounds. Never removed, moved or added. A benchmark comes back two weeks
later as usual. Pure: rows in, steps out.

WHY TODAY stays neutral (`EASED_WHY_TODAY`, `SHORTENED_WHY_TODAY`), so the coach, logs and pushes never see the
reason; the windows that eased each run are saved beside it for the app (`ease_reasons`, worded by
`backend/ease_explanations.py`).
"""

import json
from collections.abc import Iterator
from datetime import date, timedelta

from backend.plan_validation import EASY_ONLY_REFUSED_TYPES
from backend.planned_workouts import (
    EASY_SESSION_TYPES, WholeMinutes, parse_steps, planned_minutes, planned_run_minutes, step_minutes, whole_minutes,
    with_steps,
)
from backend.workout_steps import easy_steps, run_step_trims

_LONG_RUN_TYPES = ("long_easy_run",)
# What a window eases: hard sessions and the best-effort benchmark (her cycle, a skip, a long break: what the coach's
# easy-only check refuses too), plus long runs on poor recovery or when something hurts.
HARD_EASED_SESSION_TYPES = EASY_ONLY_REFUSED_TYPES
RECOVERY_EASED_SESSION_TYPES = (*HARD_EASED_SESSION_TYPES, *_LONG_RUN_TYPES)
SKIP_EASE_DAYS = 3  # after today's skip as not up to it or injured, tomorrow and the next 2 days are eased
SKIP_EASE_REASONS = ("not-up-to-it", "injury")
BREAK_EASE_DAYS = 7  # the first week back after a long break: the first run back and the 6 days after it
EASED_TITLE = "Easy run"
EASED_SESSION_TYPE = "easy_run"
EASED_WHY_TODAY = "Eased to an easy run tonight."  # neutral: never the reason (health data)
SHORTENED_WHY_TODAY = "Shortened tonight."  # an easy run only trimmed to a cap; neutral likewise
_EASY_RUN_TYPES = EASY_SESSION_TYPES


def ease_windows(today: date, recovery: dict | None, cycle: dict | None, skip_reasons: list[str | None],
                 pain_until: date | None = None) -> dict:
    """The reasons to ease tonight, by name ("cycle", "recovery", "skip", "pain"), in the order the app gives them (a
    long break's, `break_window`, is added last): each {last_day, session_types};
    the cycle's also `expected_on` (her next period's expected day) and `on_period` (she's on it).
    `recovery` and `cycle` are the coach's summaries; `skip_reasons` the reasons of today's skipped plan runs;
    `pain_until` the last day to keep easy after she said something hurts (`read_pain_ease_until`)."""
    windows = {}
    if cycle and "easy_days" in cycle:
        windows["cycle"] = {"last_day": today + timedelta(days=cycle["easy_days"]),
                            "session_types": HARD_EASED_SESSION_TYPES,
                            "expected_on": today + timedelta(days=cycle["period_expected_in_days"]),
                            "on_period": cycle["phase"] == "period"}
    if recovery and recovery["poor"]:
        windows["recovery"] = {"last_day": today + timedelta(days=recovery["easy_days"]),
                               "session_types": RECOVERY_EASED_SESSION_TYPES}
    if any(reason in SKIP_EASE_REASONS for reason in skip_reasons):
        windows["skip"] = {"last_day": today + timedelta(days=SKIP_EASE_DAYS),
                           "session_types": HARD_EASED_SESSION_TYPES}
    if pain_until is not None and pain_until > today:
        windows["pain"] = {"last_day": pain_until, "session_types": RECOVERY_EASED_SESSION_TYPES}
    return windows


LEG_DAY_SWAP_WINDOWS = ("cycle", "recovery", "skip", "pain")  # a long break's first week back keeps its leg days


def leg_day_swap_days(today: date, windows: dict) -> tuple[date, date] | None:
    """The days (tomorrow, the last one) in which a planned leg day becomes upper body and core tonight: those of
    `windows` in `LEG_DAY_SWAP_WINDOWS`. None when there's none."""
    last_days = [windows[name]["last_day"] for name in LEG_DAY_SWAP_WINDOWS if name in windows]
    last_day = max(last_days, default=None)
    return None if last_day is None or last_day <= today else (today + timedelta(days=1), last_day)


def swaps_leg_day(day: date, today: date, windows: dict) -> bool:
    """Whether a leg day on `day` falls after `today` in one of `windows` in `LEG_DAY_SWAP_WINDOWS`."""
    return any(today < day <= windows[name]["last_day"] for name in LEG_DAY_SWAP_WINDOWS if name in windows)


def break_window(first_run_back: date, level: dict) -> dict:
    """The first week back after a long break as an ease window: hard sessions and the benchmark made easy, and every
    run held to `cap`, the longest run (total and running whole minutes) of `level` (`read_week_level` of the plan
    week before the break)."""
    return {"last_day": first_run_back + timedelta(days=BREAK_EASE_DAYS - 1),
            "session_types": HARD_EASED_SESSION_TYPES,
            "cap": WholeMinutes(level["longest_run_min"], level["longest_run_run_min"])}


def _kind(row: dict) -> str | None:
    return row.get("session_type")


def _window_eases(row: dict, window: dict) -> bool:
    """Whether a window eases a run on one of its days: a session it eases, or longer than its `cap`."""
    if _kind(row) in window["session_types"]:
        return True
    if "cap" not in window:
        return False
    minutes, cap = whole_minutes(row), window["cap"]
    return minutes.total > cap.total or minutes.running > cap.running


def _easing_windows(row: dict, today: date, windows: dict) -> dict:
    """The windows that ease a run, by name: {} when it isn't still planned or none does on its day after `today`."""
    if row["status"] != "planned":
        return {}
    day = date.fromisoformat(row["scheduled_date"])
    return {name: window for name, window in windows.items()
            if today < day <= window["last_day"] and _window_eases(row, window)}


def ease_rule(row: dict, today: date, windows: dict) -> tuple[bool, WholeMinutes | None] | None:
    """How `windows` ease a run: None when it isn't eased (not still planned, in no window after `today`, or neither
    a session a window eases nor longer than a window's `cap`), else (made an easy run, the tightest cap or None)."""
    easing = _easing_windows(row, today, windows).values()
    if not easing:
        return None
    caps = [window["cap"] for window in easing if "cap" in window]
    cap = WholeMinutes(min(c.total for c in caps), min(c.running for c in caps)) if caps else None
    return any(_kind(row) in window["session_types"] for window in easing), cap


def ease_reasons(row: dict, today: date, windows: dict) -> list[dict]:
    """The windows that ease a run (`ease_rule`'s), in their order: each {reason, until (ISO)}, the cycle's
    also `expected_on` and `on_period`. [] when none does. Health data: for the app only, never printed."""
    reasons = []
    for name, window in _easing_windows(row, today, windows).items():
        reason = {"reason": name, "until": window["last_day"].isoformat()}
        if name == "cycle":
            reason |= {"expected_on": window["expected_on"].isoformat(), "on_period": window["on_period"]}
        reasons.append(reason)
    return reasons


def _seconds(row: dict, parsed=None) -> tuple[int, int]:
    """A planned run's whole (total, running) seconds: its steps' (walks left out of running), else its planned
    seconds; 0 for a distance-only run. `parsed`: its `parse_steps` result, when the caller already has it."""
    parsed = parse_steps(row.get("steps_json")) if parsed is None else parsed
    return (round((planned_minutes(row, parsed) or 0) * 60), round((planned_run_minutes(row, parsed) or 0) * 60))


def eased_run(row: dict, week_rows: list[dict], bands: dict | None, convert: bool = True,
              cap: WholeMinutes | None = None, reasons: list[dict] | None = None) -> dict | None:
    """`row` as an easy run (module docstring): the row with its new type, title, session type, steps, planned
    seconds and WHY TODAY, or None when its steps can't be read. `week_rows`: its plan week's runs (any status), whose
    planned easy runs cap it; `bands`: `heart_rate_bands`. `convert` False: only shortened to `cap` (both from `ease_rule`),
    its session type and step names kept. `reasons` (`ease_reasons`): saved as `ease_reasons` JSON
    ({from: its old session type, shortened_only, reasons})."""
    parsed = parse_steps(row.get("steps_json"))
    if parsed is None:
        return None
    caps = [_seconds(row, parsed)] + ([(cap.total * 60, cap.running * 60)] if cap else [])
    if convert:
        is_long = _kind(row) in _LONG_RUN_TYPES
        easy = [length for length in (_seconds(other) for other in week_rows if _kind(other) in _EASY_RUN_TYPES
                                      and not (is_long and _kind(other) in _LONG_RUN_TYPES)) if length[0]]
        # The week's longest easy run by total (ties to fewer running seconds); shortcut: a week with no other easy
        # run caps only at the run's own length, no plan-wide fallback.
        caps += [max(easy, key=lambda run: (run[0], -run[1]))] if easy else []
    cap_total, cap_running = min(cap[0] for cap in caps), min(cap[1] for cap in caps)
    chosen = None
    for shorter in _shortenings(easy_steps(parsed[0], bands) if convert else parsed[0]):
        chosen = shorter
        total, running = _seconds(row, (shorter, step_minutes(shorter)))
        if total <= cap_total and running <= cap_running:
            break
    changed = ({"why_today": EASED_WHY_TODAY, "title": EASED_TITLE, "session_type": EASED_SESSION_TYPE}
               if convert else  # trimmed only: a plain title, as the old one may name its rounds
               {"why_today": SHORTENED_WHY_TODAY, "title": "Walk-run" if _kind(row) == "walk_run" else EASED_TITLE})
    if reasons:
        changed["ease_reasons"] = json.dumps({"from": _kind(row), "shortened_only": not convert, "reasons": reasons})
    return {**with_steps(row, chosen), **changed}


def _shortenings(steps: list[dict]) -> Iterator[list[dict]]:
    """`steps`, then shorter versions, longest-kept first: its run steps' 15 s trims (`run_step_trims`), then one
    round fewer of its repeats at a time (down to 1 each), then those with their run steps trimmed. Shortcut: walks
    outside repeats never shorten, so a run whose walks alone pass a cap stays over it at its shortest."""
    yield from run_step_trims(steps, keep_benchmark_step=False)
    fewer, last = [], steps
    while (most := max((step["repeat"] for step in last if "repeat" in step), default=0)) > 1:
        index = next(i for i, step in enumerate(last) if step.get("repeat") == most)
        last = [*last[:index], {**last[index], "repeat": most - 1}, *last[index + 1:]]
        fewer.append(last)
    yield from fewer
    for base in fewer:
        yield from run_step_trims(base, keep_benchmark_step=False)
