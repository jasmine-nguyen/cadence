"""Why a run was eased, in plain words (`backend/ease_explanations.py`). Seam: `ease_explanation`, pure. The saved
reasons reaching Today and the run page are covered in tests/test_app_api.py."""

import json

import pytest

from backend.ease_explanations import ease_explanation


def _saved(*reasons):
    return json.dumps({"from": "intervals", "shortened_only": False, "reasons": list(reasons)})


CYCLE_BEFORE = {"reason": "cycle", "until": "2026-01-13", "expected_on": "2026-01-12", "on_period": False}
CASES = {
    "cycle_easy_past_her_expected_day": (
        _saved(CYCLE_BEFORE), "Your period is expected around 12 Jan, so hard runs are easy until 13 Jan."),
    "cycle_easy_until_her_expected_day": (
        _saved({**CYCLE_BEFORE, "until": "2026-01-12"}),
        "Your period is expected around 12 Jan, so hard runs are easy until then."),
    "cycle_on_her_period": (
        _saved({**CYCLE_BEFORE, "expected_on": "2026-02-07", "on_period": True}),
        "Your period has started, so hard runs are easy until 13 Jan."),
    "skip": (_saved({"reason": "skip", "until": "2026-01-03"}),
             "You skipped a run as not up to it or injured, so hard runs are easy until 3 Jan."),
    "pain_then_break_in_saved_order": (
        _saved({"reason": "pain", "until": "2026-01-03"}, {"reason": "break", "until": "2026-01-09"}),
        "You said something hurts, so hard and long runs are easy until 3 Jan."
        " You're back after a long break, so this first week back is gentler."),
    "an_unknown_reason_is_skipped": (
        _saved({"reason": "moon", "until": "2026-01-03"}, {"reason": "recovery", "until": "2026-01-03"}),
        "Your recovery has been low, so hard and long runs are easy until 3 Jan."),
    "eased_before_reasons_were_saved": (None, None),
    "bad_json": ("{not json", None),
    "only_unknown_reasons": (_saved({"reason": "moon", "until": "2026-01-03"}), None),
    "an_unreadable_date": (_saved({"reason": "recovery", "until": "soon"}), None),
}


@pytest.mark.parametrize("saved, expected", CASES.values(), ids=CASES)
def test_each_saved_reason_reads_as_its_own_sentence_and_unreadable_ones_give_none(saved, expected):
    assert ease_explanation(saved, "2026-01-02") == expected


@pytest.mark.parametrize("run_day, expected", [
    ("2026-01-12", "Your period is expected around 12 Jan, so hard runs are easy until 13 Jan."),
    ("2026-01-13", "Your period is due any day now, so hard runs are easy until 13 Jan."),
], ids=["on_the_expected_day", "past_the_expected_day"])
def test_a_run_past_her_expected_day_says_her_period_is_due_and_never_names_the_past_day(run_day, expected):
    assert ease_explanation(_saved(CYCLE_BEFORE), run_day) == expected
