"""The planner's reply format (`backend/workout_planner.py`): the JSON schemas Claude must follow."""

import pytest

from backend.workout_planner import ADJUSTMENT_JSON_SCHEMA, NEW_PLAN_JSON_SCHEMA


def _walk(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk(value)


@pytest.mark.parametrize("schema", [NEW_PLAN_JSON_SCHEMA, ADJUSTMENT_JSON_SCHEMA], ids=["new_plan", "adjustment"])
def test_plan_schema_uses_only_structured_output_features(schema):
    for node in _walk(schema):
        assert "minimum" not in node and "maximum" not in node and "maxItems" not in node
        assert node.get("minItems", 0) <= 1
        if node.get("type") == "object":
            assert node.get("additionalProperties") is False
            assert set(node.get("required", [])) == set(node["properties"])
