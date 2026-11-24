"""Planner blocks as watch steps (`backend/workout_steps.py`).

Flattening, repeat groups, the easy and hard bands and fractional minutes are checked through `save_plan` in
`tests/test_plan_generation.py`; this covers the bands that sample plan never uses.
"""

import pytest

from backend.workout_steps import block_seconds, coros_steps


# Steady runs (the 5-min benchmark) top out at LTHR 153; a walk keeps the walking band whatever its effort.
@pytest.mark.parametrize("kind, effort, name, low, high", [
    ("run", "steady", "Steady run", 130, 153),
    ("walk", "hard", "Hard walk", 80, 125),
])
def test_coros_steps_gives_each_effort_its_heart_rate_band(kind, effort, name, low, high):
    blocks = [{"repeat": 1, "steps": [{"kind": kind, "effort": effort, "duration_s": 300}]}]

    assert coros_steps(blocks) == [{"name": name, "duration_minutes": 5, "intensity_low": low, "intensity_high": high}]
    assert block_seconds(blocks) == 300
