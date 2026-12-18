"""Which runs the nightly check eases in plain code, and how: no Claude (ADR-009).

A reason to ease opens a window of days from tomorrow, each with the sessions it eases: poor recovery
(`RECOVERY_EASY_DAYS`: hard sessions, the benchmark and long runs), her cycle's easing window (`CYCLE_EASY_DAYS`: hard
sessions and the benchmark) and today's plan run skipped as not up to it or injured (`SKIP_EASE_DAYS`: the same).

An eased run stays on its day as an easy run: its run steps become "Easy run" steps with her easy heart-rate band
(none without her values), walks and repeats stay. It's never longer than planned, nor than its plan week's longest
easy run (long runs left out when easing a long run), in total and running seconds: the longest 15-second trim of
its run steps that fits, else the shortest one. Never removed, moved or added. A benchmark comes back two weeks
later as usual. Pure: rows in, steps out.
"""

import json
from datetime import date, timedelta

from backend.menstrual_cycle import CYCLE_EASED_SESSION_TYPES
from backend.planned_workouts import (
    EASY_SESSION_TYPES, parse_steps, planned_minutes, planned_run_minutes, step_minutes,
)
from backend.recovery_signals import EASABLE_SESSION_TYPES
from backend.workout_steps import easy_steps, run_step_trims

SKIP_EASE_DAYS = 3  # after today's skip as not up to it or injured, tomorrow and the next 2 days are eased
SKIP_EASE_REASONS = ("not-up-to-it", "injury")
SKIP_EASED_SESSION_TYPES = CYCLE_EASED_SESSION_TYPES  # hard sessions and the benchmark, never long easy runs
EASED_TITLE = "Easy run"
EASED_SESSION_TYPE = "easy_run"
EASED_WHY_TODAY = "Eased to an easy run tonight."  # neutral: never the reason (health data)
_LONG_RUN_TYPES = ("long_easy_run", "long")  # `long`: the database type of older rows with no session type
_EASY_RUN_TYPES = (*EASY_SESSION_TYPES, "long", "walk")


def ease_windows(today: date, recovery: dict | None, cycle: dict | None, skip_reasons: list[str | None]) -> dict:
    """The reasons to ease tonight, by name ("recovery", "cycle", "skip"): each {last_day, session_types}.
    `recovery` and `cycle` are the coach's summaries; `skip_reasons` the reasons of today's skipped plan runs."""
    windows = {}
    if recovery and recovery["poor"]:
        windows["recovery"] = {"last_day": today + timedelta(days=recovery["easy_days"]),
                               "session_types": EASABLE_SESSION_TYPES}
    if cycle and "easy_days" in cycle:
        windows["cycle"] = {"last_day": today + timedelta(days=cycle["easy_days"]),
                            "session_types": CYCLE_EASED_SESSION_TYPES}
    if any(reason in SKIP_EASE_REASONS for reason in skip_reasons):
        windows["skip"] = {"last_day": today + timedelta(days=SKIP_EASE_DAYS),
                           "session_types": SKIP_EASED_SESSION_TYPES}
    return windows


def _kind(row: dict) -> str | None:
    return row.get("session_type") or row.get("type")


def needs_easing(row: dict, today: date, windows: dict) -> bool:
    """Whether a still-planned plan run falls in one of `windows` (after `today`) and is a session it eases."""
    day = date.fromisoformat(row["scheduled_date"])
    return row["status"] == "planned" and any(
        today < day <= window["last_day"] and _kind(row) in window["session_types"] for window in windows.values())


def _seconds(row: dict, parsed=None) -> tuple[int, int]:
    """A planned run's whole (total, running) seconds: its steps' (walks left out of running), else its planned
    seconds; 0 for a distance-only run. `parsed`: its `parse_steps` result, when the caller already has it."""
    parsed = parse_steps(row.get("steps_json")) if parsed is None else parsed
    return (round((planned_minutes(row, parsed) or 0) * 60), round((planned_run_minutes(row, parsed) or 0) * 60))


def eased_run(row: dict, week_rows: list[dict], bands: dict | None) -> dict | None:
    """`row` as an easy run (module docstring): the row with its new type, title, session type, steps, planned
    seconds and WHY TODAY, or None when its steps can't be read. `week_rows`: its plan week's runs (any status), whose
    planned easy runs cap it; `bands`: `heart_rate_bands`."""
    parsed = parse_steps(row.get("steps_json"))
    if parsed is None:
        return None
    is_long = _kind(row) in _LONG_RUN_TYPES
    easy = [length for length in (_seconds(other) for other in week_rows if _kind(other) in _EASY_RUN_TYPES
                                  and not (is_long and _kind(other) in _LONG_RUN_TYPES)) if length[0]]
    # The week's longest easy run by total (ties to fewer running seconds); shortcut: a week with no other easy run
    # caps only at the run's own length, no plan-wide fallback.
    caps = [_seconds(row, parsed)] + ([max(easy, key=lambda run: (run[0], -run[1]))] if easy else [])
    cap_total, cap_running = min(cap[0] for cap in caps), min(cap[1] for cap in caps)
    chosen = None
    for trimmed in run_step_trims(easy_steps(parsed[0], bands), keep_benchmark_step=False):
        chosen = trimmed
        total, running = _seconds(row, (trimmed, step_minutes(trimmed)))
        if total <= cap_total and running <= cap_running:
            break
    seconds = round(step_minutes(chosen) * 60) or row.get("planned_duration_s")
    return {**row, "type": "run", "title": EASED_TITLE, "session_type": EASED_SESSION_TYPE,
            "steps_json": json.dumps(chosen), "planned_duration_s": seconds, "why_today": EASED_WHY_TODAY}
