"""Planner blocks as watch steps (`backend/workout_steps.py`).

Flattening, repeat groups, the easy and hard bands and fractional minutes are checked through `save_plan` in
`tests/test_plan_generation.py`; this covers the bands that sample plan never uses, and saved steps read back as display blocks.
"""

import pytest

from backend.workout_steps import block_seconds, coros_steps, step_blocks


# Steady runs (the 5-min benchmark) stay below LTHR 153; a walk keeps the walking band whatever its effort.
@pytest.mark.parametrize("kind, effort, name, low, high", [
    ("run", "steady", "Steady run", 135, 148),
    ("walk", "hard", "Hard walk", 90, 120),
])
def test_coros_steps_gives_each_effort_its_heart_rate_band(kind, effort, name, low, high):
    blocks = [{"repeat": 1, "steps": [{"kind": kind, "effort": effort, "duration_s": 300}]}]

    assert coros_steps(blocks) == [{"name": name, "duration_minutes": 5, "intensity_low": low, "intensity_high": high}]
    assert block_seconds(blocks) == 300


def _block(*steps, repeat=1):
    return {"repeat": repeat, "steps": [{"kind": kind, "effort": effort, "duration_s": s} for kind, effort, s in steps]}


# The walk-run round trip (warm-up, repeat, cool-down) is checked end to end through the Workout Detail address in
# tests/test_app_api.py; these are the shapes it doesn't use.
@pytest.mark.parametrize("steps, expected", [
    # A single easy run is plain: warm-up and cool-down need 2+ items.
    (coros_steps([_block(("run", "easy", 1800))]),
     [{"header": "plain", "repeat": 1,
       "steps": [{"kind": "run", "effort": "easy", "durationS": 1800, "hrLow": 100, "hrHigh": 135}]}]),
    # Benchmark-shaped: walk, steady run, walk. The middle run stays plain.
    (coros_steps([_block(("walk", "easy", 300)), _block(("run", "steady", 300)), _block(("walk", "easy", 300))]),
     [{"header": "warmup", "repeat": 1,
       "steps": [{"kind": "walk", "effort": "easy", "durationS": 300, "hrLow": 90, "hrHigh": 120}]},
      {"header": "plain", "repeat": 1,
       "steps": [{"kind": "run", "effort": "steady", "durationS": 300, "hrLow": 135, "hrHigh": 148}]},
      {"header": "cooldown", "repeat": 1,
       "steps": [{"kind": "walk", "effort": "easy", "durationS": 300, "hrLow": 90, "hrHigh": 120}]}]),
    # A step name Cadence didn't write reads as a run with no effort.
    ([{"name": "Tempo", "duration_minutes": 1.5, "intensity_low": 140, "intensity_high": 150}],
     [{"header": "plain", "repeat": 1,
       "steps": [{"kind": "run", "effort": None, "durationS": 90, "hrLow": 140, "hrHigh": 150}]}]),
])
def test_step_blocks_turns_saved_watch_steps_back_into_display_blocks(steps, expected):
    assert step_blocks(steps) == expected
