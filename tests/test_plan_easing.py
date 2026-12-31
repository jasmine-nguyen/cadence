"""Which runs the nightly check eases and how (`backend/plan_easing.py`).

Seams: `ease_windows` + `ease_rule` (tonight's reasons and a run → eased or not) and `eased_run` (a run and its
plan week → the easy run), all pure. The whole night (the save, the coach never asked) is covered through
`run_nightly` in tests/test_nightly.py.
"""

import json
from datetime import date, timedelta

import pytest

from backend.plan_easing import break_window, ease_reasons, ease_rule, ease_windows, eased_run
from tests.support.core_rows import JAS_HEART_RATE
from tests.support.fake_coros_api import easy_run_steps, intervals_steps
from tests.support.health_summaries import CALM_RECOVERY, LUTEAL_CYCLE, POOR_RECOVERY
from backend.workout_steps import heart_rate_bands

TODAY = date(2026, 12, 3)
CYCLE_NOT_YET = {"phase": "luteal", "period_expected_in_days": 5}

WINDOW_CASES = {
    # (recovery, cycle, today's skip reasons, the run: days ahead, session type, status; eased)
    "cycle_eases_intervals_tomorrow": (CALM_RECOVERY, LUTEAL_CYCLE, [], (1, "intervals", "planned"), True),
    "cycle_eases_fartlek_in_3_days": (CALM_RECOVERY, LUTEAL_CYCLE, [], (3, "fartlek", "planned"), True),
    "cycle_eases_a_benchmark": (CALM_RECOVERY, LUTEAL_CYCLE, [], (1, "benchmark", "planned"), True),
    "intervals_in_4_days_are_past_the_window": (CALM_RECOVERY, LUTEAL_CYCLE, [], (4, "intervals", "planned"), False),
    "intervals_today_are_already_run": (CALM_RECOVERY, LUTEAL_CYCLE, [], (0, "intervals", "planned"), False),
    "cycle_never_eases_a_long_run": (CALM_RECOVERY, LUTEAL_CYCLE, [], (1, "long_easy_run", "planned"), False),
    "luteal_outside_the_window_eases_nothing": (CALM_RECOVERY, CYCLE_NOT_YET, [], (1, "intervals", "planned"), False),
    "no_cycle_summary_eases_nothing": (CALM_RECOVERY, None, [], (1, "intervals", "planned"), False),
    "poor_recovery_eases_a_long_run": (POOR_RECOVERY, None, [], (3, "long_easy_run", "planned"), True),
    "poor_recovery_never_eases_an_easy_run": (POOR_RECOVERY, None, [], (1, "easy_run", "planned"), False),
    "not_up_to_it_eases_intervals": (CALM_RECOVERY, None, ["not-up-to-it"], (2, "intervals", "planned"), True),
    "injury_eases_a_benchmark": (CALM_RECOVERY, None, ["injury"], (3, "benchmark", "planned"), True),
    "a_skip_never_eases_a_long_run": (CALM_RECOVERY, None, ["injury"], (1, "long_easy_run", "planned"), False),
    "too_busy_eases_nothing": (CALM_RECOVERY, None, ["too-busy"], (1, "intervals", "planned"), False),
    "a_skip_with_no_reason_eases_nothing": (CALM_RECOVERY, None, [None], (1, "intervals", "planned"), False),
    "a_run_already_done_stays": (POOR_RECOVERY, None, [], (1, "intervals", "done"), False),
}


@pytest.mark.parametrize("recovery, cycle, skip_reasons, run, eased", WINDOW_CASES.values(), ids=WINDOW_CASES)
def test_each_reason_eases_only_its_sessions_in_the_next_3_days(recovery, cycle, skip_reasons, run, eased):
    days_ahead, session_type, status = run
    row = {"scheduled_date": (TODAY + timedelta(days=days_ahead)).isoformat(), "session_type": session_type,
           "status": status}

    windows = ease_windows(TODAY, recovery, cycle, skip_reasons)

    assert (ease_rule(row, TODAY, windows) is not None) is eased
    assert bool(ease_reasons(row, TODAY, windows)) is eased


def test_an_eased_run_saves_every_reason_that_eased_it_cycle_first_with_her_old_session_type():
    # Thu 3 Dec: poor recovery, her cycle (expected in 2 days), an injury skip and pain to Sat 5 Dec all ease
    # tomorrow's intervals; the reasons come in a fixed order whatever order the windows are in.
    windows = ease_windows(TODAY, POOR_RECOVERY, LUTEAL_CYCLE, ["injury"], date(2026, 12, 5))
    row = _run("intervals", intervals_steps(), day="2026-12-04")

    reasons = ease_reasons(row, TODAY, dict(reversed(windows.items())))
    eased = eased_run(row, [], None, *ease_rule(row, TODAY, windows), reasons)

    assert json.loads(eased["ease_reasons"]) == {"from": "intervals", "shortened_only": False, "reasons": [
        {"reason": "cycle", "until": "2026-12-06", "expected_on": "2026-12-05", "on_period": False},
        {"reason": "recovery", "until": "2026-12-06"},
        {"reason": "skip", "until": "2026-12-06"},
        {"reason": "pain", "until": "2026-12-05"},
    ]}
    assert "ease_reasons" not in eased_run(row, [], None)


@pytest.mark.parametrize("days_ahead, session_type, eased", [
    (2, "intervals", True), (2, "long_easy_run", True), (3, "intervals", False), (1, "easy_run", False),
])
def test_pain_eases_hard_and_long_runs_to_its_last_day(days_ahead, session_type, eased):
    row = {"scheduled_date": (TODAY + timedelta(days=days_ahead)).isoformat(), "session_type": session_type,
           "status": "planned"}
    windows = ease_windows(TODAY, CALM_RECOVERY, None, [], TODAY + timedelta(days=2))

    assert (ease_rule(row, TODAY, windows) is not None) is eased


def _run(session_type, steps, day="2026-12-04"):
    return {"id": session_type, "scheduled_date": day, "status": "planned", "type": "run", "title": "Planned",
            "session_type": session_type, "steps_json": json.dumps(steps), "planned_duration_seconds": 0,
            "planned_distance_km": None, "why_today": "As planned."}


HARD_INTERVALS = intervals_steps()


@pytest.mark.parametrize("heart_rate, run_band", [(JAS_HEART_RATE, {"intensity_low": 100, "intensity_high": 135}),
                                                  ], ids=["her values"])
def test_intervals_become_an_easy_run_of_the_same_shape_with_her_easy_band_or_none(heart_rate, run_band):
    # Walks and the repeat stay; each run step becomes an easy run with her easy band. Planned at 22 min with 8 min
    # running, under the week's 30-min easy run, so nothing is cut.
    week = [_run("easy_run", easy_run_steps(30), day="2026-12-06")]
    eased = eased_run(_run("intervals", HARD_INTERVALS), week, heart_rate_bands(heart_rate))

    walk = {"name": "Easy walk", "duration_minutes": 5, "intensity_low": 90, "intensity_high": 120}
    assert json.loads(eased["steps_json"]) == [
        walk,
        {"repeat": 4, "steps": [{"name": "Easy run", "duration_minutes": 2, **run_band},
                                {"name": "Easy walk", "duration_minutes": 1, "intensity_low": 90,
                                 "intensity_high": 120}]},
        walk,
    ]
    assert (eased["session_type"], eased["type"], eased["title"], eased["planned_duration_seconds"], eased["why_today"]) == (
        "easy_run", "run", "Easy run", 22 * 60, "Eased to an easy run tonight.")


@pytest.mark.parametrize("session_type, steps, week, seconds", [
    # A long run is cut to the week's longest easy run (other long runs don't count).
    ("long_easy_run", easy_run_steps(45), [_run("easy_run", easy_run_steps(30), day="2026-12-06"),
                                           _run("long_easy_run", easy_run_steps(50), day="2026-12-07")], 30 * 60),
    # A benchmark's 5-minute steady step goes too: no result is expected from an easy run.
    ("benchmark", [{"name": "Easy walk", "duration_minutes": 5}, {"name": "Steady run", "duration_minutes": 5},
                   {"name": "Easy walk", "duration_minutes": 5}], [], 15 * 60),
    # Never longer than planned, even when the week's easy run is longer.
    ("intervals", easy_run_steps(20), [_run("easy_run", easy_run_steps(40), day="2026-12-06")], 20 * 60),
    # [A7] The cap counts running minutes too: the week's longest easy run is a walk-run with 10 min of running.
    ("intervals", [{"name": "Hard run", "duration_minutes": 30}],
     [_run("walk_run", [{"name": "Easy walk", "duration_minutes": 30}, {"name": "Easy run", "duration_minutes": 10}],
           day="2026-12-06")], 10 * 60),
    # [A8] Intervals whose walks keep them over the week's 15-min easy run even with every run step cut to 30 s
    # (5 + 4 × 1.5 + 5 = 16 min) drop rounds instead: 1 round of 2-min easy run + 1-min walk, 13 min.
    ("intervals", HARD_INTERVALS, [_run("easy_run", easy_run_steps(15), day="2026-12-06")], 13 * 60),
], ids=["long run cut to the week's easy run", "benchmark", "never longer than planned", "running minutes capped",
        "rounds dropped when trims can't fit"])
def test_an_eased_run_is_never_longer_than_planned_nor_than_the_weeks_longest_easy_run(session_type, steps, week,
                                                                                       seconds):
    eased = eased_run(_run(session_type, steps), week, None)

    assert eased["planned_duration_seconds"] == seconds
    assert "Steady run" not in eased["steps_json"]


def test_a_run_whose_steps_cant_be_read_isnt_eased():
    assert eased_run(dict(_run("intervals", []), steps_json="not json"), [], None) is None


# The first week back from Fri 4 Dec, held to a 25-min longest run (20 min running) from the week before the break.
BREAK_LEVEL = {"longest_run_min": 25, "longest_run_run_min": 20}
WALK_RUN_40 = [{"name": "Easy walk", "duration_minutes": 10}, {"name": "Easy run", "duration_minutes": 30}]


@pytest.mark.parametrize("session_type, steps, day, expected", [
    # Made easy and held to the cap: all running here, so the 20-min running cap is what binds.
    ("intervals", easy_run_steps(30), "2026-12-04", ("easy_run", "Easy run", 20 * 60, "Eased to an easy run tonight.")),
    # An easy run too long keeps its type and 10-min walk: only its run step is trimmed, to 25 min in all, and its
    # title no longer names the old length.
    ("walk_run", WALK_RUN_40, "2026-12-10", ("walk_run", "Walk-run", 25 * 60, "Shortened tonight.")),
    ("long_easy_run", easy_run_steps(45), "2026-12-10", ("long_easy_run", "Easy run", 20 * 60, "Shortened tonight.")),
    ("easy_run", easy_run_steps(20), "2026-12-10", None),  # within the cap: untouched
    ("intervals", easy_run_steps(30), "2026-12-11", None),  # the day after the week back
], ids=["hard session", "too long a walk-run", "too long a long run", "easy run within the cap",
        "after the week back"])
def test_the_first_week_back_is_made_easy_and_held_to_the_longest_run_of_the_week_before_the_break(
        session_type, steps, day, expected):
    windows = {"break": break_window(date(2026, 12, 4), BREAK_LEVEL)}
    row = _run(session_type, steps, day=day)

    if expected is None:
        assert ease_rule(row, TODAY, windows) is None
        assert ease_reasons(row, TODAY, windows) == []
        return
    assert ease_reasons(row, TODAY, windows) == [{"reason": "break", "until": "2026-12-10"}]
    assert ease_rule(row, TODAY, windows) is not None
    eased = eased_run(row, [], None, *ease_rule(row, TODAY, windows))
    assert (eased["session_type"], eased["title"], eased["planned_duration_seconds"], eased["why_today"]) == expected


def test_a_walk_run_in_the_first_week_back_is_never_left_longer_than_the_week_before_the_breaks_longest_run():
    # [A5] The week before the break (a deload) had a 25-min longest run, 5 min of it running. The week back's walk
    # run is 34 min (8 × 1-min runs, 26 min of walks): trimming its run steps alone can't reach 25 min, yet the card
    # says no run in the first week back is longer than that week's longest run.
    walk = {"name": "Easy walk", "duration_minutes": 5}
    steps = [walk, {"repeat": 8, "steps": [{"name": "Easy run", "duration_minutes": 1},
                                           {"name": "Easy walk", "duration_minutes": 2}]}, walk]
    row = _run("walk_run", steps)
    windows = {"break": break_window(date(2026, 12, 4), {"longest_run_min": 25, "longest_run_run_min": 5})}

    eased = eased_run(row, [], None, *ease_rule(row, TODAY, windows))

    assert eased["planned_duration_seconds"] <= 25 * 60


def test_a_run_eased_on_her_period_saves_that_she_is_on_it_and_her_next_expected_day():
    # [A3] Thu 3 Dec, day 1 of her period (next expected in 27 days): tomorrow's intervals are eased to Sun 6 Dec.
    windows = ease_windows(TODAY, None, {"phase": "period", "period_expected_in_days": 27, "easy_days": 3}, [])

    assert ease_reasons(_run("intervals", intervals_steps(), day="2026-12-04"), TODAY, windows) == [
        {"reason": "cycle", "until": "2026-12-06", "expected_on": "2026-12-30", "on_period": True}]
