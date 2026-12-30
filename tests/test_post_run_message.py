"""The Today screen's post-run line: plain code, built from saved data only."""

import re
from datetime import date

from backend.post_run_message import post_run_message

TODAY = date(2026, 11, 25)  # a Wednesday


def _run(actual_duration_seconds, actual_distance_km, planned_duration_seconds=2400):
    """A done row as `read_plan_workouts` returns it."""
    return {
        "id": "run-1", "scheduled_date": TODAY.isoformat(), "type": "run", "title": "Easy run",
        "steps_json": None, "planned_duration_seconds": planned_duration_seconds, "status": "done",
        "session_type": "easy_run", "why_today": None, "adjustment_reason": None,
        "actual_duration_seconds": actual_duration_seconds, "actual_distance_km": actual_distance_km,
    }


def _next(day, title, minutes=40):
    return {"date": day, "title": title, "minutes": minutes}


def test_the_message_uses_her_numbers_rating_and_next_session_in_two_sentences_for_every_situation():
    cases = [
        # (case, run, five-step rating, next run, units, fragments that must appear, fragments that must not)
        ("as planned, felt hard, a run tomorrow",
         _run(2470, 5.02), "hard", _next("2026-11-26", "Tempo run"), "km",
         ["5.02 km", "41:10", "8:12 /km", "as planned", "It felt hard", "Tempo run is tomorrow."], ["/mi"]),
        ("shorter than planned, no rating, rest first",
         _run(1445, 3.10), None, _next("2026-11-27", "Long run"), "km",
         ["3.10 km", "24:05", "7:46 /km", "24 of the 40 minutes planned", "Rest tomorrow, then Long run on Friday."],
         ["as planned", "felt"]),
        ("as planned, a max effort, a run tomorrow",
         _run(2470, 5.02), "max_effort", _next("2026-11-26", "Tempo run"), "km",
         ["as planned", "That was a max effort, so rest up well", "Tempo run is tomorrow."], ["felt"]),
        ("longer than planned, felt light, nothing next",
         _run(3150, 6.40), "light", None, "km",
         ["6.40 km", "52:30", "8:12 /km", "past the 40 minutes planned", "It felt light, a good sign",
          "last session in your plan for now."], ["as planned"]),
        ("as planned, felt very light, rest first",
         _run(2470, 5.02), "very_light", _next("2026-11-27", "Long run"), "km",
         ["as planned", "It felt very light, a good sign: rest tomorrow"], []),
        ("indoor (no distance), moderate, strength tomorrow",
         _run(2400, None), "moderate", _next("2026-11-26", "Upper body strength"), "km",
         ["40:00", "as planned", "Moderate is where you want to be", "Upper body strength is tomorrow."],
         [" km", "/km", "–"]),
        ("in miles, no rating, next session more than 6 days ahead",
         _run(2470, 5.02), None, _next("2026-12-05", "Long run"), "mi",
         ["3.12 mi", "41:10", "13:12 /mi", "as planned", "Rest tomorrow, then Long run on Saturday 5 Dec."],
         ["km", "felt"]),
    ]
    for case, run, effort_rating, next_run, units, present, absent in cases:
        message = post_run_message(run, effort_rating, next_run, units, TODAY)

        for fragment in present:
            assert fragment in message, (case, fragment, message)
        for fragment in absent:
            assert fragment not in message, (case, fragment, message)
        assert message.endswith("."), (case, message)
        assert len(re.split(r"[.!?]\s+", message.strip())) == 2, (case, message)


def test_the_minutes_clause_switches_exactly_at_the_nightly_checks_done_share_and_the_longer_share():
    # [A1] 40 minutes planned: 0.8 (32:00) still counts as done in full, like the nightly check; 1.1 (44:00) isn't "past".
    cases = [
        (1919, "32 of the 40 minutes planned"),
        (1920, "40 minutes as planned"),
        (2640, "40 minutes as planned"),
        (2641, "past the 40 minutes planned"),
    ]
    for seconds, fragment in cases:
        message = post_run_message(_run(seconds, 4.0), None, None, "km", TODAY)
        assert fragment in message, (seconds, message)


def test_a_run_short_of_its_plan_but_counted_done_never_claims_the_full_planned_minutes():
    # [A2] 32 of 40 minutes is done in full for the nightly check, but "the full 40 minutes" would be untrue.
    message = post_run_message(_run(1920, 4.0), None, None, "km", TODAY)

    assert "full 40 minutes" not in message, message


def test_planned_minutes_come_from_the_steps_and_a_run_without_them_or_a_time_gets_no_minutes_claim():
    # [A3] Steps win over planned_duration_seconds (30 min of steps vs 40); no planned minutes → no minutes clause;
    # no recorded time → nothing compared with the plan.
    steps = '[{"duration_minutes": 30}]'
    cases = [
        ("steps say 30 minutes", _run(1800, 4.0) | {"steps_json": steps}, ["30 minutes as planned"], ["40"]),
        ("no planned minutes", _run(2400, 5.0, planned_duration_seconds=None), ["done as planned"], ["minutes"]),
        ("no recorded time", _run(None, 3.0), ["3.00 km saved from your watch."], ["as planned", "minutes", "/km"]),
        ("no time or distance", _run(None, None), ["Easy run saved from your watch."], ["as planned", "km"]),
    ]
    for case, run, present, absent in cases:
        message = post_run_message(run, None, None, "km", TODAY)
        for fragment in present:
            assert fragment in message, (case, fragment, message)
        for fragment in absent:
            assert fragment not in message, (case, fragment, message)
        assert len(re.split(r"[.!?]\s+", message.strip())) == 2, (case, message)


def test_the_next_session_is_named_by_weekday_up_to_six_days_ahead_and_with_its_date_from_a_week_on():
    # [A4] Wed 25 Nov: Tue 1 Dec is 6 days ahead; Wed 2 Dec (7 days) would read as today's weekday without its date.
    cases = [
        ("2026-12-01", "Rest tomorrow, then Long run on Tuesday."),
        ("2026-12-02", "Rest tomorrow, then Long run on Wednesday 2 Dec."),
    ]
    for day, ending in cases:
        message = post_run_message(_run(2470, 5.02), None, _next(day, "Long run"), "km", TODAY)
        assert message.endswith(ending), (day, message)
