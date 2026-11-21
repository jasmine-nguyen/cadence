"""The 5-minute benchmark result (`backend/benchmark_results.py`).

Seam: `benchmark_distance_m(detail)`, the raw coros-mcp `fetch_activity_detail` reply in, the metres
covered in the 5-minute effort out (None when it can't be told apart). The warm-up and cool-down
walks are also 5 minutes long, so they are the first and last laps and never the result.
"""

import pytest

from tests.support.fake_coros_api import activity_detail, benchmark_run_laps

WARM_UP, COOL_DOWN = (300, 420), (300, 410)


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        (activity_detail(*benchmark_run_laps(780)), 780),
        (activity_detail(WARM_UP, (240, 500), (301, 790), (240, 500), COOL_DOWN), 790),  # the watch ran a second over
        (activity_detail(WARM_UP, (600, 1200), COOL_DOWN), None),  # no 5-minute effort, only the walks
        (activity_detail(WARM_UP, (300, 760), (300, 780), COOL_DOWN), None),  # two: can't tell which
        (activity_detail(WARM_UP, (240, 500), (300, None), (240, 500), COOL_DOWN), None),  # no distance recorded
        ({"summary": {"totalTime": 1380}}, None),  # no laps at all
    ],
    ids=["benchmark run", "a second over", "no 5-min lap", "two 5-min laps", "no distance", "no laps"],
)
def test_benchmark_distance_is_the_single_5_minute_lap_between_the_warm_up_and_cool_down(detail, expected):
    from backend.benchmark_results import benchmark_distance_m

    assert benchmark_distance_m(detail) == expected
