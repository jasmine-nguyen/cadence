"""Why the nightly check eased a run, in plain words for the app: `workouts.ease_reasons` (`plan_easing.ease_reasons`)
into one sentence per reason, in their saved order. Health data: only for her own login, never logged, sent to the
coach or put in a push. A run eased before reasons were saved has none, and keeps its WHY TODAY line."""

import json
from datetime import date

from backend.planned_workouts import DONE_STATUS, PLANNED_STATUS

CYCLE_BEFORE_PERIOD = "Your period is expected around {expected_on}, so hard runs are easy until {until}."
CYCLE_BEFORE_PERIOD_SAME_DAY = "Your period is expected around {expected_on}, so hard runs are easy until then."
CYCLE_PERIOD_DUE = "Your period is due any day now, so hard runs are easy until {until}."
CYCLE_ON_PERIOD = "Your period has started, so hard runs are easy until {until}."
REASON_SENTENCES = {
    "recovery": "Your recovery has been low, so hard and long runs are easy until {until}.",
    "skip": "You skipped a run as not up to it or injured, so hard runs are easy until {until}.",
    "pain": "You said something hurts, so hard and long runs are easy until {until}.",
    "break": "You're back after a long break, so this first week back is gentler.",
}


def _day(iso: str) -> str:
    """'2026-01-12' as '12 Jan'."""
    day = date.fromisoformat(iso)
    return f"{day.day} {day:%b}"


def _sentence(reason: dict, run_day: str) -> str | None:
    until = _day(reason["until"])
    if reason["reason"] == "cycle":
        if reason.get("on_period"):
            return CYCLE_ON_PERIOD.format(until=until)
        if reason["expected_on"] < run_day:  # late, or past by the time she runs: never "expected around" a past day
            return CYCLE_PERIOD_DUE.format(until=until)
        template = CYCLE_BEFORE_PERIOD_SAME_DAY if reason["expected_on"] == reason["until"] else CYCLE_BEFORE_PERIOD
        return template.format(expected_on=_day(reason["expected_on"]), until=until)
    template = REASON_SENTENCES.get(reason["reason"])
    return template.format(until=until) if template else None


def ease_explanation(ease_reasons: str | None, run_day: str) -> str | None:
    """The saved reasons' sentences joined with spaces, for a run on `run_day` (ISO); None without any it can read
    (NULL, bad JSON, only unknown codes: an unknown or unreadable reason is skipped)."""
    try:
        reasons = json.loads(ease_reasons)["reasons"] if ease_reasons else []
    except (ValueError, TypeError, KeyError):
        return None
    sentences = []
    for reason in reasons if isinstance(reasons, list) else []:
        try:
            sentence = _sentence(reason, run_day)
        except (ValueError, TypeError, KeyError):
            sentence = None
        if sentence:
            sentences.append(sentence)
    return " ".join(sentences) or None


def run_why(row: dict) -> str | None:
    """A run row's WHY TODAY for the app: why the nightly check eased it (`ease_explanation`, while it's still planned
    or done), else its saved line."""
    eased = (ease_explanation(row["ease_reasons"], row["scheduled_date"])
             if row["status"] in (PLANNED_STATUS, DONE_STATUS) else None)
    return eased or row["why_today"]
