"""Her period starts and the cycle maths (`backend/menstrual_cycle.py`).

Seam: `summarise_cycle(starts, today)`, pure: her logged starts (as `read_period_starts` returns them) in, only
the phase, the days to her next period and (inside the easing window) `easy_days` out. Never a date.
"""

from datetime import date, timedelta

import pytest

TODAY = date(2026, 12, 3)


def _starts(*days_back):
    """Logged starts `days_back` days before TODAY (negative: a future day), newest first, shaped like the reads."""
    days = sorted((TODAY - timedelta(days=back) for back in days_back), reverse=True)
    return [{"id": f"start-{index}", "date": day.isoformat()} for index, day in enumerate(days)]


def _cycle(phase, expected_in, eased=False):
    return {"phase": phase, "period_expected_in_days": expected_in, **({"easy_days": 3} if eased else {})}


CYCLES = {
    # (days back of each logged start, the summary)
    "no starts logged: nothing to say": ((), None),
    "one start, 28-day default: period expected in 3, late luteal is eased": ((25,), _cycle("luteal", 3, True)),
    "one start, period expected in 4: luteal but not eased yet": ((24,), _cycle("luteal", 4)),
    "expected in 14: the luteal phase starts": ((14,), _cycle("luteal", 14)),
    "expected in 18: follicular": ((10,), _cycle("follicular", 18)),
    "logged today: period day 1 is eased": ((0,), _cycle("period", 28, True)),
    "period day 2 is eased": ((1,), _cycle("period", 27, True)),
    "period day 3: still her period, no longer eased": ((2,), _cycle("period", 26)),
    "two starts 32 days apart: her own length, expected in 2": ((62, 30), _cycle("luteal", 2, True)),
    "a 60-day gap is ignored, her 30-day gap counts: expected in 5": ((115, 55, 25), _cycle("luteal", 5)),
    "only a 14-day gap: ignored, so the 28-day default": ((39, 25), _cycle("luteal", 3, True)),
    "a future start is ignored": ((-3, 25), _cycle("luteal", 3, True)),
    "late by 2 days: expected now, still eased": ((30,), _cycle("luteal", 0, True)),
    "late by 5 days: still summarised": ((33,), _cycle("luteal", 0, True)),
    "late by 6 days: too unsure to say anything": ((34,), None),
}


@pytest.mark.parametrize("days_back, expected", CYCLES.values(), ids=CYCLES)
def test_the_cycle_summary_gives_only_phase_and_days_to_her_next_period_eased_late_luteal_and_period_days_1_2(
    days_back, expected
):
    from backend.menstrual_cycle import summarise_cycle

    assert summarise_cycle(_starts(*days_back), TODAY) == expected


GAP_LIMITS = {
    # [A1] (days back of each logged start, the summary): a gap counts only inside 21-45 days, and only the latest
    # 6 valid gaps make her length.
    "a 45-day gap counts: her length is 45, expected in 20": ((70, 25), _cycle("follicular", 20)),
    "a 46-day gap is ignored: the 28-day default": ((71, 25), _cycle("luteal", 3, True)),
    "a 21-day gap counts: her length is 21, expected in 11": ((31, 10), _cycle("luteal", 11)),
    "a 20-day gap is ignored: the 28-day default": ((30, 10), _cycle("follicular", 18)),
    "an older 40-day gap beyond the latest 6 doesn't count: 30 days, expected in 3": (
        (247, 207, 177, 147, 117, 87, 57, 27), _cycle("luteal", 3, True)),
}


@pytest.mark.parametrize("days_back, expected", GAP_LIMITS.values(), ids=GAP_LIMITS)
def test_her_cycle_length_counts_only_gaps_of_21_to_45_days_and_only_her_latest_6(days_back, expected):
    from backend.menstrual_cycle import summarise_cycle

    assert summarise_cycle(_starts(*days_back), TODAY) == expected


EASED = _cycle("luteal", 2, True)
NEEDS_COACH = {
    # [A2] (summary, the run: days ahead, session type, one of her own added runs?, plan status; coach needed)
    "intervals_tomorrow": (EASED, (1, "intervals", False, "active"), True),
    "fartlek_in_3_days": (EASED, (3, "fartlek", False, "active"), True),
    "benchmark_tomorrow": (EASED, (1, "benchmark", False, "active"), True),
    "intervals_in_4_days_are_past_the_window": (EASED, (4, "intervals", False, "active"), False),
    "intervals_today_are_already_run": (EASED, (0, "intervals", False, "active"), False),
    "a_long_run_isnt_eased": (EASED, (1, "long_easy_run", False, "active"), False),
    "her_own_added_run_isnt_the_planners": (EASED, (1, "intervals", True, "active"), False),
    "a_paused_plan": (EASED, (1, "intervals", False, "paused"), False),
    "luteal_outside_the_window": (_cycle("luteal", 5), (1, "intervals", False, "active"), False),
    "no_summary": (None, (1, "intervals", False, "active"), False),
}


@pytest.mark.parametrize("cycle, run, needed", NEEDS_COACH.values(), ids=NEEDS_COACH)
def test_only_the_easing_window_with_the_plans_intervals_fartlek_or_benchmark_in_the_next_3_days_needs_the_coach(
    backend_db, cycle, run, needed
):
    from backend.menstrual_cycle import cycle_needs_coach
    from tests.support.core_rows import seed_user_with_plan

    database = backend_db[0]
    days_ahead, session_type, added, status = run
    workout = dict(day=(TODAY + timedelta(days=days_ahead)).isoformat(), session_type=session_type)
    if added:
        workout["plan_id"] = None
    user_id, _ = seed_user_with_plan(database, workout, status=status)

    assert cycle_needs_coach(database, user_id, TODAY, cycle) is needed
