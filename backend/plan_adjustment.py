"""Preview Claude's nightly plan adjustment for fixed example nights. Read-only: no database, no COROS.

Run from the repo root with one example name, or `all`:
    PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m backend.plan_adjustment all

With no name it lists the examples and calls nothing. Cost: one paid Claude call (Opus) per example night,
two if the first reply fails the checks, so `all` is five to ten calls. The prompts are
`backend/prompts/coaching_rules.md` + `backend/prompts/nightly_adjustment.md`. The nightly job doesn't use this yet.
"""

import sys
from datetime import date, datetime, timedelta

from backend.coros_client import MELBOURNE
from backend.plan_generation import format_workout_lines
from backend.workout_planner import format_failure
from backend.secrets import fill_from_env, get_secrets
from backend.workout_planners.claude import ask_claude

_NORMAL_DAILY = [{"sleep_hrv": 56, "hrv_baseline": 55, "rhr": 58, "training_load": 35, "load_ratio": 1.0}] * 3
_LOW_DAILY = [
    {"sleep_hrv": 46, "hrv_baseline": 55, "rhr": 61, "training_load": 62, "load_ratio": 1.5},
    {"sleep_hrv": 44, "hrv_baseline": 55, "rhr": 62, "training_load": 65, "load_ratio": 1.55},
    {"sleep_hrv": 43, "hrv_baseline": 55, "rhr": 62, "training_load": 66, "load_ratio": 1.6},
]

# The coming week: (days after today, session type, title, minutes). Dates not listed are rest days.
_WEEK = [
    (1, "easy_run", "Easy run 30 min", 30),
    (2, "intervals", "Intervals 5 × 1 min", 35),
    (4, "easy_run", "Easy run 30 min", 30),
    (6, "long_easy_run", "Long easy run 45 min", 45),
]


def _night(today: date, outcome: str, daily: list[dict], cycle: dict | None = None) -> dict:
    """One example night: today's easy run with `outcome` (done/missed), then the coming week."""
    night = {
        "today": today.isoformat(),
        "is_sunday": today.weekday() == 6,
        "today_outcomes": [{"workout_id": "w-today", "date": today.isoformat(), "title": "Easy run 30 min",
                            "status": outcome}],
        "upcoming": [
            {"workout_id": f"w-{offset}", "date": (today + timedelta(days=offset)).isoformat(), "week": 3,
             "session_type": session_type, "title": title, "duration_min": minutes}
            for offset, session_type, title, minutes in _WEEK
        ],
        "daily": [dict(day, date=(today - timedelta(days=back)).isoformat())
                  for back, day in zip((2, 1, 0), daily)],
        "life_events": [],
    }
    if cycle is not None:
        night["cycle"] = cycle
    return night


def example_situations(today: date) -> dict[str, dict]:
    """The example nights, one per rule. Each is a night the nightly check would send to the planner
    (a Sunday or a day that didn't go to plan), except `normal`, which checks the default.
    Add more nights (e.g. CAD-20's scenarios) as one entry each."""
    sunday = today + timedelta(days=(6 - today.weekday()) % 7)
    return {
        "normal": _night(today, "done", _NORMAL_DAILY),
        "missed_run": _night(today, "missed", _NORMAL_DAILY),
        "period_soon": _night(sunday, "done", _NORMAL_DAILY,
                              cycle={"phase": "luteal", "period_expected_in_days": 2}),
        "low_recovery": _night(today, "missed", _LOW_DAILY),
        "sunday_review": _night(sunday, "done", _NORMAL_DAILY),
    }


def adjust_plan(creds: dict, situation: dict, client=None) -> dict:
    """Ask the planner whether tonight's plan needs changing. Never raises for a failed call.

    Returns {ok, status, error_type?, usage, duration_ms, adjustment?}.
    """
    return ask_claude(creds, lambda planner: planner.adjust_plan(situation), client)


def format_adjustment(result: dict) -> str:
    if not result.get("ok"):
        return format_failure("No decision", result)
    adjustment = result["adjustment"]
    lines = []
    if adjustment.get("no_change"):
        lines.append("No change")
    for change in adjustment.get("changes", []):
        lines.append(f"{change.get('action')} {change.get('kind')} "
                     f"{change.get('from_date') or '-'} → {change.get('date')}  {change.get('workout_id') or ''}")
        if change.get("workout"):
            lines += format_workout_lines(change["workout"])
        lines.append(f"  why: {change.get('reason')}")
    lines.append(f"Summary: {adjustment.get('summary')}")
    usage = result.get("usage") or {}
    lines.append(
        f"(tokens in/out: {usage.get('input_tokens')}/{usage.get('output_tokens')}; "
        f"took {result.get('duration_ms')} ms. Nothing was saved.)"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    situations = example_situations(datetime.now(MELBOURNE).date())
    choice = argv[0] if argv else None
    if choice != "all" and choice not in situations:
        print(f"Pick an example night, or all: {', '.join(situations)}")
        return 2
    creds = fill_from_env(get_secrets(), ("CLAUDE_API_KEY",))
    names = list(situations) if choice == "all" else [choice]
    all_ok = True
    for name in names:
        print(f"\n== {name} ({situations[name]['today']}) ==")
        result = adjust_plan(creds, situations[name])
        print(format_adjustment(result))
        all_ok = all_ok and result["ok"]
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
