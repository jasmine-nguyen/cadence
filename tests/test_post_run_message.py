"""The Today screen's post-run line: plain code, built from saved data only."""

import re
from datetime import date

from backend.post_run_message import post_run_message

TODAY = date(2026, 11, 25)  # a Wednesday


def _run(actual_duration_s, actual_distance_km, planned_duration_s=2400):
    """A done row as `read_plan_workouts` returns it."""
    return {
        "id": "run-1", "scheduled_date": TODAY.isoformat(), "type": "run", "title": "Easy run",
        "steps_json": None, "planned_duration_s": planned_duration_s, "status": "done",
        "session_type": "easy_run", "why_today": None, "adjustment_reason": None,
        "actual_duration_s": actual_duration_s, "actual_distance_km": actual_distance_km,
    }


def _next(day, title, minutes=40):
    return {"date": day, "title": title, "minutes": minutes}


def test_the_message_uses_her_numbers_rating_and_next_session_in_two_sentences_for_every_situation():
    cases = [
        # (case, run, felt, next run, units, fragments that must appear, fragments that must not)
        ("as planned, felt hard, a run tomorrow",
         _run(2470, 5.02), "hard", _next("2026-11-26", "Tempo run"), "km",
         ["5.02 km", "41:10", "8:12 /km", "as planned", "It felt hard", "Tempo run is tomorrow."], ["/mi"]),
        ("shorter than planned, no rating, rest first",
         _run(1445, 3.10), None, _next("2026-11-27", "Long run"), "km",
         ["3.10 km", "24:05", "7:46 /km", "24 of the 40 minutes planned", "Rest tomorrow, then Long run on Friday."],
         ["as planned", "felt"]),
        ("longer than planned, felt easy, nothing next",
         _run(3150, 6.40), "easy", None, "km",
         ["6.40 km", "52:30", "8:12 /km", "past the 40 minutes planned", "It felt easy",
          "last session in your plan for now."], ["as planned"]),
        ("indoor (no distance), just right, strength tomorrow",
         _run(2400, None), "just_right", _next("2026-11-26", "Upper body strength"), "km",
         ["40:00", "as planned", "Just right", "Upper body strength is tomorrow."], [" km", "/km", "–"]),
        ("in miles, no rating, next session more than 6 days ahead",
         _run(2470, 5.02), None, _next("2026-12-05", "Long run"), "mi",
         ["3.12 mi", "41:10", "13:12 /mi", "as planned", "Rest tomorrow, then Long run on Saturday 5 Dec."],
         ["km", "felt"]),
    ]
    for case, run, felt, next_run, units, present, absent in cases:
        message = post_run_message(run, felt, next_run, units, TODAY)

        for fragment in present:
            assert fragment in message, (case, fragment, message)
        for fragment in absent:
            assert fragment not in message, (case, fragment, message)
        assert message.endswith("."), (case, message)
        assert len(re.split(r"[.!?]\s+", message.strip())) == 2, (case, message)
        # Deterministic: the same saved inputs always give the same line.
        assert post_run_message(run, felt, next_run, units, TODAY) == message, case
