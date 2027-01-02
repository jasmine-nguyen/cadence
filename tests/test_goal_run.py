"""Tests for backend/goal_run.py: her easy pace from her finished runs, and the goal run it gives."""

from datetime import date
from functools import partial

import pytest

from backend.goal_run import goal_run_targets, read_easy_min_per_km
from tests.support.core_rows import finished_easy_run, seed_user_with_plan

TODAY = date(2027, 1, 2)
_done = partial(finished_easy_run, TODAY)

PACE_CASES = {
    "the_middle_of_her_runs_with_walks_taken_out": ([_done(2, 8), _done(4, 9), _done(6, 12)], 9),
    "only_her_newest_five": ([*[_done(day, 8) for day in range(1, 6)], *[_done(day, 12) for day in range(10, 17)]], 8),
    # 1.8 km in 30 min is 16.7 a km: with the walks taken out the running would come out slower still (17.6).
    "never_slower_than_the_whole_run": ([_done(2, 20 / (1.8 - 10 / 15)), _done(4, 20 / (1.8 - 10 / 15))], 16.7),
    "one_run_is_too_few": ([_done(2, 8)], None),
    "a_run_cut_short_is_left_out": ([_done(2, 8), _done(4, 8, minutes=20)], None),
    "hard_runs_are_left_out": ([_done(2, 8), _done(4, 8, session_type="intervals")], None),
    "planned_runs_are_left_out": ([_done(2, 8), _done(4, 8, status="planned")], None),
    "old_runs_are_left_out": ([_done(2, 8), _done(61, 8)], None),
    "an_impossible_distance_is_left_out": ([_done(2, 8), _done(4, 1)], None),
}


@pytest.mark.parametrize("runs, expected", PACE_CASES.values(), ids=PACE_CASES)
def test_her_easy_pace_comes_from_her_newest_finished_easy_runs(backend_db, runs, expected):
    database = backend_db[0]
    user_id, _ = seed_user_with_plan(database, *map(dict, runs))

    assert read_easy_min_per_km(database, user_id, TODAY) == expected


def test_a_goal_run_is_as_long_as_her_own_pace_makes_it():
    assert goal_run_targets("5k", "balanced", 13) == {
        "goal_type": "5k", "easy_min_per_km": 13, "pace_measured": True, "run_min": 65,
        "longest_run_min_before": 60, "longest_stretch_min_before": 55, "week_run_min_before": 130}
    # No finished runs: the usual guess, said to be one. A 10K is a run-walk, so it has no longest stretch.
    assert goal_run_targets("10k", "habit", None) == {
        "goal_type": "10k", "easy_min_per_km": 10, "pace_measured": False, "run_min": 65,
        "longest_run_min_before": 60, "longest_stretch_min_before": None, "week_run_min_before": 130}
    assert goal_run_targets("habit", "habit", 13) == {"goal_type": "habit"}
