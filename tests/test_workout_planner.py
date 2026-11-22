"""The planner's reply format (`backend/workout_planner.py`): the JSON schema Claude must follow,
and `parse_week`, which turns a decoded reply into a week or refuses it."""

import pytest

from backend.workout_planner import ADJUSTMENT_JSON_SCHEMA, NEW_PLAN_JSON_SCHEMA, PLAN_JSON_SCHEMA, parse_week
from tests.support.week_plans import PLAN_DATES, sample_week, week_with


def _walk(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


@pytest.mark.parametrize("schema", [PLAN_JSON_SCHEMA, NEW_PLAN_JSON_SCHEMA, ADJUSTMENT_JSON_SCHEMA],
                         ids=["week", "new_plan", "adjustment"])
def test_plan_schema_uses_only_structured_output_features(schema):
    for node in _walk(schema):
        assert "minimum" not in node and "maximum" not in node and "maxItems" not in node
        assert node.get("minItems", 0) <= 1
        if node.get("type") == "object":
            assert node.get("additionalProperties") is False
            assert set(node.get("required", [])) == set(node["properties"])


@pytest.mark.parametrize(
    "week",
    [
        week_with(6, session_type="tempo"),
        week_with(5, duration_min=20),  # a rest day with minutes
        week_with(6, duration_min=-1),
        week_with(0, duration_min=True),
        week_with(0, duration_min="30"),
        week_with(6, date="2026-10-10"),
        {"days": sample_week()["days"][:6] + [sample_week()["days"][5]], "rationale": "x"},
        {"days": sample_week()["days"] + [sample_week()["days"][0]], "rationale": "x"},
        {"days": sample_week()["days"][:6] + ["rest"], "rationale": "x"},
        {"days": sample_week()["days"], "rationale": "   "},
    ],
    ids=["unknown_type", "rest_with_minutes", "negative_minutes", "bool_minutes", "string_minutes", "wrong_date",
         "duplicate_date", "eight_days", "day_not_object", "blank_rationale"],
)
def test_parse_week_rejects_bad_weeks(week):
    with pytest.raises(ValueError):
        parse_week(week, PLAN_DATES)


def test_parse_week_accepts_zero_minute_non_rest_and_missing_optional_text():
    # 0 minutes is allowed (>= 0); a missing hr_target or reason becomes "".
    week = week_with(0, duration_min=0)
    del week["days"][2]["hr_target"]
    plan = parse_week(week, PLAN_DATES)
    assert plan.days[0].duration_min == 0
    assert plan.days[2].hr_target == ""
