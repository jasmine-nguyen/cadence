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


def test_heart_rate_bands_from_jas_values_are_the_bands_her_watch_always_had():
    # The fixed bands every saved run was built with before the values were per person.
    assert heart_rate_bands(JAS_HEART_RATE) == {
        "walk": (90, 120), "easy": (100, 135), "steady": (135, 148), "hard": (148, 162)}


def test_heart_rate_bands_follow_another_persons_own_values():
    assert heart_rate_bands({"lthr_bpm": 165, "max_hr_bpm": 185}) == {
        "walk": (97, 130), "easy": (108, 145), "steady": (145, 160), "hard": (160, 178)}


@pytest.mark.parametrize("lthr, max_hr, hard", [
    (200, 201, (194, 197)),  # 96% of max (193) would sit under hard's low
    (100, 120, (97, 115)),
    (119, 120, (115, 118)),
    (220, 221, (213, 216)),
    (219, 230, (212, 221)),
])
def test_heart_rate_bands_hard_top_stays_above_its_low_at_the_allowed_range_edges(lthr, max_hr, hard):
    assert heart_rate_bands({"lthr_bpm": lthr, "max_hr_bpm": max_hr})["hard"] == hard


def test_every_band_has_low_under_high_and_under_max_hr_for_every_pair_migration_0023_allows():
    # 0023's CHECKs: LTHR 100–220, max HR 120–230 and above LTHR.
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
    ("walk", "hard", "Hard walk", 90, 120),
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


def _block(*steps, repeat=1):
    return {"repeat": repeat, "steps": [{"kind": kind, "effort": effort, "duration_s": s} for kind, effort, s in steps]}


# The walk-run round trip (warm-up, repeat, cool-down) is checked end to end through the Workout Detail address in
# tests/test_app_api.py; these are the shapes it doesn't use.
@pytest.mark.parametrize("steps, expected", [
    # A single easy run is plain: warm-up and cool-down need 2+ items.
    (coros_steps([_block(("run", "easy", 1800))], JAS_BANDS),
     [{"header": "plain", "repeat": 1,
       "steps": [{"kind": "run", "effort": "easy", "durationS": 1800, "hrLow": 100, "hrHigh": 135}]}]),
    # Benchmark-shaped: walk, steady run, walk. The middle run stays plain.
    (coros_steps([_block(("walk", "easy", 300)), _block(("run", "steady", 300)), _block(("walk", "easy", 300))],
                 JAS_BANDS),
     [{"header": "warmup", "repeat": 1,
       "steps": [{"kind": "walk", "effort": "easy", "durationS": 300, "hrLow": 90, "hrHigh": 120}]},
      {"header": "plain", "repeat": 1,
       "steps": [{"kind": "run", "effort": "steady", "durationS": 300, "hrLow": 135, "hrHigh": 148}]},
      {"header": "cooldown", "repeat": 1,
       "steps": [{"kind": "walk", "effort": "easy", "durationS": 300, "hrLow": 90, "hrHigh": 120}]}]),
    # A step with no heart-rate values reads back with no band.
    (coros_steps([_block(("run", "easy", 600))], None),
     [{"header": "plain", "repeat": 1,
       "steps": [{"kind": "run", "effort": "easy", "durationS": 600, "hrLow": None, "hrHigh": None}]}]),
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
    # A run step loses 15 s with its heart-rate keys kept; the warm-up and cool-down walks keep their length.
    ([_walk(5), _run(20, intensity_low=100, intensity_high=135), _walk(5)], False,
     [_walk(5), _run(19.75, intensity_low=100, intensity_high=135), _walk(5)]),
    # The longest run step goes first.
    ([_run(1), _run(10), _run(0.25)], False, [_run(1), _run(9.75), _run(0.25)]),
    # A repeat group's run step is trimmed inside the group; its walks stay.
    ([_walk(5), {"repeat": 4, "steps": [_run(2), _walk(1)]}, _walk(5)], False,
     [_walk(5), {"repeat": 4, "steps": [_run(1.75), _walk(1)]}, _walk(5)]),
    # The smallest cut first: a single step's 15 s before a repeated step's 8 × 15 s.
    ([_run(10), {"repeat": 8, "steps": [_run(1), _walk(2)]}], False,
     [_run(9.75), {"repeat": 8, "steps": [_run(1), _walk(2)]}]),
    ([{"repeat": 8, "steps": [_run(2), _walk(1)]}, _run(1)], False,
     [{"repeat": 8, "steps": [_run(2), _walk(1)]}, _run(0.75)]),
    # The benchmark's single 5-minute steady step is kept; only its easy running shortens. Not kept, it's the longest.
    ([_walk(5), _run(4), _run(5, "Steady"), _walk(5)], True, [_walk(5), _run(3.75), _run(5, "Steady"), _walk(5)]),
    ([_walk(5), _run(4), _run(5, "Steady"), _walk(5)], False, [_walk(5), _run(4), _run(4.75, "Steady"), _walk(5)]),
    # A distance step and a step name Cadence didn't write keep their length.
    ([{"name": "Easy run", "duration_meters": 2000}, {"name": "Strides", "duration_minutes": 4}, _run(1)], False,
     [{"name": "Easy run", "duration_meters": 2000}, {"name": "Strides", "duration_minutes": 4}, _run(0.75)]),
    # Nothing can lose 15 s without going under 30 s (a step already under 30 s stays): None.
    ([_walk(5), _run(0.5), _run(0.25), {"repeat": 3, "steps": [_run(0.5), _walk(1)]}], False, None),
    ([_walk(5), _run(5, "Steady"), _walk(5)], True, None),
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


INTERVALS_STEPS = [
    {"name": "Easy walk", "duration_minutes": 5, "intensity_low": 90, "intensity_high": 120},
    {"repeat": 4, "steps": [{"name": "Hard run", "duration_minutes": 2, "intensity_low": 148, "intensity_high": 162},
                            {"name": "Easy walk", "duration_minutes": 1}]},
    {"name": "Steady run", "duration_meters": 1000},
]


@pytest.mark.parametrize("bands, target", [
    (JAS_BANDS, {"intensity_low": 100, "intensity_high": 135}),
    (None, {}),  # no heart-rate values: an effort target, no heart-rate keys
])
def test_easy_steps_make_every_run_step_an_easy_run_on_her_easy_band_and_keep_walks_lengths_and_repeats(bands, target):
    eased = easy_steps(copy.deepcopy(INTERVALS_STEPS), bands)

    assert eased == [
        INTERVALS_STEPS[0],
        {"repeat": 4, "steps": [{"name": "Easy run", "duration_minutes": 2, **target},
                                {"name": "Easy walk", "duration_minutes": 1}]},
        {"name": "Easy run", "duration_meters": 1000, **target},
    ]
