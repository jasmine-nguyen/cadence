"""Suggest the next 7 days (tomorrow plus 6) from COROS data, for the current plan's weekly split.
Read-only: nothing is written.

Run from the repo root:  python -m backend.week_suggestion [--user-id ID]  (the id is needed with more than one user)
"""

import argparse
import dataclasses
import os
import sys
import time
from datetime import date, datetime, timedelta

from backend.cli_errors import CliError, cli_failures, resolve_user_id, stored_coros_credentials
from backend.coros_client import MELBOURNE, CorosReader
from backend.db import connect
from backend.workout_planner import format_failure
from backend.workout_planners.claude import ClaudePlanner, make_client
from backend.secrets import fill_from_env, get_secrets
from backend.weekly_split import WeeklySplit, WeeklySplitError, read_weekly_split

KEYS = ("CLAUDE_API_KEY", "TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN")  # COROS logins come from her stored row


def plan_dates(today: date) -> list[str]:
    return [(today + timedelta(days=offset)).isoformat() for offset in range(1, 8)]


def _ms(started: float) -> int:
    return int((time.monotonic() - started) * 1000)


def suggest_week(creds: dict, reader=None, client=None, today: date | None = None, *, split: WeeklySplit) -> dict:
    """Read COROS, ask the planner for a week with `split`'s run and strength days, and report. Never raises
    for a failed read or plan.

    Returns {ok, stage, status, error_type?, problems?, duration_ms, coros_ms, claude_ms, usage, plan?}.
    """
    started = time.monotonic()
    today = today or datetime.now(MELBOURNE).date()
    dates = plan_dates(today)
    result = {"ok": False, "stage": "read", "status": None, "coros_ms": None, "claude_ms": None, "usage": {}}

    read_started = time.monotonic()
    try:
        if reader is None:
            region = creds.get("COROS_REGION") or os.environ.get("COROS_REGION", "us")
            reader = CorosReader(creds["COROS_EMAIL"], creds["COROS_PASSWORD"], region)
        data = reader.read(today)
    except Exception as error:
        result.update(coros_ms=_ms(read_started), status="read_error", error_type=type(error).__name__)
        result["duration_ms"] = _ms(started)
        return result
    result["coros_ms"] = _ms(read_started)

    result["stage"] = "plan"
    plan_started = time.monotonic()
    try:
        planner = ClaudePlanner(client if client is not None else make_client(creds["CLAUDE_API_KEY"]))
        outcome = planner.suggest_week(data, dates, split)
    except Exception as error:  # e.g. a missing key or SDK
        result.update(claude_ms=_ms(plan_started), status="api_error", error_type=type(error).__name__)
        result["duration_ms"] = _ms(started)
        return result

    result.update(ok=outcome.ok, status=outcome.status, usage=outcome.usage, claude_ms=_ms(plan_started))
    if outcome.ok:
        result["plan"] = dataclasses.asdict(outcome.plan)
    else:
        result["error_type"] = outcome.error_type
        if outcome.problems:
            result["problems"] = outcome.problems
    result["duration_ms"] = _ms(started)
    return result


def format_week(result: dict) -> str:
    if not result.get("ok"):
        return format_failure(f"No suggestion (stage={result.get('stage')})", result)
    plan = result["plan"]
    lines = [f"{'Date':<12}{'Session':<16}{'Min':>5}  {'HR target':<22}{'Title':<24}Reason"]
    for day in plan["days"]:
        weekday = date.fromisoformat(day["date"]).strftime("%a")
        lines.append(
            f"{weekday} {day['date'][5:]:<8}{day['session_type']:<16}{day['duration_min']:>5}  "
            f"{day['hr_target'] or '-':<22}{day['title']:<24}{day['reason']}"
        )
    lines += ["", f"Why: {plan['rationale']}"]
    usage = result.get("usage") or {}
    lines.append(
        f"(tokens in/out: {usage.get('input_tokens')}/{usage.get('output_tokens')}; "
        f"took {result.get('duration_ms')} ms. Nothing was written to COROS.)"
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print a suggested next 7 days for the plan's weekly split (writes nothing).")
    parser.add_argument("--user-id", help="whose week to suggest (default: the only user)")
    args = parser.parse_args(argv or [])
    with cli_failures((WeeklySplitError,)):  # its text holds only numbers
        secrets = fill_from_env(get_secrets(), KEYS)
        database = connect(secrets)
        user_id = resolve_user_id(database, args.user_id)
        creds = stored_coros_credentials(database, secrets, user_id)
        split = read_weekly_split(database, user_id)
        if split is None:
            raise CliError("no active plan")
    print(f"weekly split: {split.describe()}")
    result = suggest_week(creds, split=split)
    print(format_week(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
