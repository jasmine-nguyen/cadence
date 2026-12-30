"""Planner blocks as watch steps (`backend/workout_steps.py`).

Flattening, repeat groups, the easy and hard bands and fractional minutes are checked through `save_plan` in
`tests/test_plan_generation.py`; this covers the bands from a person's own values, the bands that sample plan never
uses, steps with no heart-rate values, and saved steps read back as display blocks.
"""

import copy

import pytest

from backend.workout_steps import (
    benchmark_effort_index, block_seconds, coros_steps, easy_distance_steps, easy_steps, heart_rate_bands,
    read_heart_rate, run_step_trims, step_blocks,
)
from tests.support.core_rows import JAS_BANDS, JAS_HEART_RATE, new_user, set_heart_rate
from tests.support.fake_coros_api import intervals_steps


def test_heart_rate_bands_follow_another_persons_own_values():
    assert heart_rate_bands({"lthr_bpm": 165, "max_hr_bpm": 185}) == {
        "walk": (97, 130), "easy": (108, 145), "steady": (145, 160), "hard": (160, 178)}


@pytest.mark.parametrize("lthr, max_hr, hard", [
    (119, 120, (115, 118)),
])
def test_heart_rate_bands_hard_top_stays_above_its_low_at_the_allowed_range_edges(lthr, max_hr, hard):
    assert heart_rate_bands({"lthr_bpm": lthr, "max_hr_bpm": max_hr})["hard"] == hard


def test_every_band_has_low_under_high_and_under_max_hr_for_every_pair_migration_0023_allows():
    # The database's CHECKs: LTHR 100–220, max HR 120–230 and above LTHR.
    for lthr in range(100, 221):
        for max_hr in range(max(120, lthr + 1), 231):
            for low, high in heart_rate_bands({"lthr_bpm": lthr, "max_hr_bpm": max_hr}).values():
                assert low < high < max_hr, (lthr, max_hr)


def test_no_heart_rate_values_means_no_bands():
    assert heart_rate_bands(None) is None


def test_read_heart_rate_needs_both_values_and_reads_only_that_persons_row(backend_db):
    database = backend_db[0]
    jas, partner = new_user(database), new_user(database)
    set_heart_rate(database, jas)

    assert read_heart_rate(database, jas) == JAS_HEART_RATE
    assert read_heart_rate(database, partner) is None
    database.execute("UPDATE users SET lthr_bpm = 160 WHERE id = ?", (partner,))
    assert read_heart_rate(database, partner) is None  # LTHR alone isn't enough for the hard band
    assert read_heart_rate(database, "no-such-user") is None


# Steady runs (the 5-min benchmark) stay below LTHR 153; a walk keeps the walking band whatever its effort.
@pytest.mark.parametrize("kind, effort, name, low, high", [
    ("run", "steady", "Steady run", 135, 148),
])
def test_coros_steps_gives_each_effort_its_heart_rate_band(kind, effort, name, low, high):
    blocks = [{"repeat": 1, "steps": [{"kind": kind, "effort": effort, "duration_s": 300}]}]

    assert coros_steps(blocks, JAS_BANDS) == [
        {"name": name, "duration_minutes": 5, "intensity_low": low, "intensity_high": high}]
    assert block_seconds(blocks) == 300


def test_steps_without_heart_rate_values_carry_only_their_name_and_length():
    blocks = [{"repeat": 1, "steps": [{"kind": "walk", "effort": "easy", "duration_s": 300}]},
              {"repeat": 2, "steps": [{"kind": "run", "effort": "hard", "duration_s": 60}]}]

    assert coros_steps(blocks, None) == [
        {"name": "Easy walk", "duration_minutes": 5},
        {"repeat": 2, "steps": [{"name": "Hard run", "duration_minutes": 1}]}]
    assert easy_distance_steps(2.5, None) == [{"name": "Easy run", "duration_meters": 2500}]
    assert easy_distance_steps(2.5, JAS_BANDS) == [
        {"name": "Easy run", "duration_meters": 2500, "intensity_low": 100, "intensity_high": 135}]


# The walk-run round trip (warm-up, repeat, cool-down) is checked end to end through the Workout Detail address in
# tests/test_app_api.py; these are the shapes it doesn't use.
@pytest.mark.parametrize("steps, expected", [
    # A step name Cadence didn't write reads as a run with no effort.
    ([{"name": "Tempo", "duration_minutes": 1.5, "intensity_low": 140, "intensity_high": 150}],
     [{"header": "plain", "repeat": 1,
       "steps": [{"kind": "run", "effort": None, "durationS": 90, "hrLow": 140, "hrHigh": 150}]}]),
])
def test_step_blocks_turns_saved_watch_steps_back_into_display_blocks(steps, expected):
    assert step_blocks(steps) == expected


def _walk(minutes):
    return {"name": "Easy walk", "duration_minutes": minutes}


def _run(minutes, effort="Easy", **band):
    return {"name": f"{effort} run", "duration_minutes": minutes, **band}


@pytest.mark.parametrize("steps, keep_benchmark_step, expected", [
    # The smallest cut first: a single step's 15 s before a repeated step's 8 × 15 s.
    ([_run(10), {"repeat": 8, "steps": [_run(1), _walk(2)]}], False,
     [_run(9.75), {"repeat": 8, "steps": [_run(1), _walk(2)]}]),
    ([{"repeat": 8, "steps": [_run(2), _walk(1)]}, _run(1)], False,
     [{"repeat": 8, "steps": [_run(2), _walk(1)]}, _run(0.75)]),
    ([_walk(5), _run(4), _run(5, "Steady"), _walk(5)], False, [_walk(5), _run(4), _run(4.75, "Steady"), _walk(5)]),
    # A distance step and a step name Cadence didn't write keep their length.
    ([{"name": "Easy run", "duration_meters": 2000}, {"name": "Strides", "duration_minutes": 4}, _run(1)], False,
     [{"name": "Easy run", "duration_meters": 2000}, {"name": "Strides", "duration_minutes": 4}, _run(0.75)]),
    # A second steady step is never trimmed onto 5:00: that would leave the benchmark two 5-minute efforts, no result.
    ([_walk(5), _run(4), _run(5.25, "Steady"), _run(5, "Steady"), _walk(5)], True,
     [_walk(5), _run(3.75), _run(5.25, "Steady"), _run(5, "Steady"), _walk(5)]),
    ([_walk(5), _run(5.25, "Steady"), _run(5, "Steady"), _walk(5)], True, None),
    ([_walk(5), _run(4), _run(5.25, "Steady"), _run(5, "Steady"), _walk(5)], False,
     [_walk(5), _run(4), _run(5, "Steady"), _run(5, "Steady"), _walk(5)]),
])
def test_run_step_trims_takes_15_seconds_off_one_run_step_keeping_walks_and_the_benchmark_step(
        steps, keep_benchmark_step, expected):

    before = copy.deepcopy(steps)

    trims = run_step_trims(steps, keep_benchmark_step)

    assert next(trims) is steps  # as planned first
    assert next(trims, None) == expected
    assert steps == before  # a new list: the saved steps it read are never changed


def test_run_step_trims_keeps_a_benchmark_to_one_5_minute_effort_through_every_trim_until_none_is_left():
    # Longer steady steps (single and repeated) shrink past many trims, never onto 5:00; the rest trims on.
    steps = [_walk(5), _run(6, "Steady"), _run(5, "Steady"), {"repeat": 2, "steps": [_run(5.5, "Steady"), _walk(1)]},
             _run(3), _walk(5)]

    trims = list(run_step_trims(steps, True))

    assert all(benchmark_effort_index(trimmed) == 2 for trimmed in trims)
    assert trims[-1] == [_walk(5), _run(5.25, "Steady"), _run(5, "Steady"),
                         {"repeat": 2, "steps": [_run(5.25, "Steady"), _walk(1)]}, _run(0.5), _walk(5)]


INTERVALS_STEPS = [*intervals_steps()[:2], {"name": "Steady run", "duration_meters": 1000}]


@pytest.mark.parametrize("bands, target", [
    (JAS_BANDS, {"intensity_low": 100, "intensity_high": 135}),
    (None, {}),  # no heart-rate values: an effort target, no heart-rate keys
])
def test_easy_steps_make_every_run_step_an_easy_run_on_her_easy_band_and_keep_walks_lengths_and_repeats(bands, target):
    eased = easy_steps(copy.deepcopy(INTERVALS_STEPS), bands)

    assert eased == [
        INTERVALS_STEPS[0],
        {"repeat": 4, "steps": [{"name": "Easy run", "duration_minutes": 2, **target},
                                INTERVALS_STEPS[1]["steps"][1]]},
        {"name": "Easy run", "duration_meters": 1000, **target},
    ]
