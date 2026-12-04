"""Checks the Lambda error alarms and the cost budget in infra/main/alerts.tf.

There's no Terraform harness in the tests, so this reads the HCL text: the
`errors` alarm's for_each map and its `period` line, resolving
`each.value.<field>` against each key's map entry, and the budget's
`cost_filter` blocks.
"""

import re
from pathlib import Path

ALERTS_TF = Path(__file__).resolve().parent.parent / "infra" / "main" / "alerts.tf"
ONE_DAY_SECONDS = 86400


def _braced_block(text: str, start: int) -> str:
    """The text from `start` through the `}` closing the first `{` after it."""
    depth = 0
    for index in range(text.index("{", start), len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    raise AssertionError("block isn't closed")


def _resource_block(resource_type: str, name: str) -> str:
    text = ALERTS_TF.read_text()
    return _braced_block(text, text.index(f'resource "{resource_type}" "{name}"'))


def _errors_alarm_block() -> str:
    return _resource_block("aws_cloudwatch_metric_alarm", "errors")


def _budget_cost_filters() -> list[tuple[str, list[str]]]:
    """Each `cost_filter` block of the monthly budget as (name, values)."""
    block = _resource_block("aws_budgets_budget", "monthly_cost")
    filters = []
    for match in re.finditer(r"^\s*cost_filter\s*\{", block, re.MULTILINE):
        body = _braced_block(block, match.start())
        name = re.search(r'\bname\s*=\s*"([^"]*)"', body)
        values = re.search(r"\bvalues\s*=\s*\[([^\]]*)\]", body)
        assert name and values, f"incomplete cost_filter: {body}"
        filters.append((name.group(1), re.findall(r'"([^"]*)"', values.group(1))))
    return filters


def _for_each_entries(block: str) -> dict[str, str]:
    """Maps each for_each key (e.g. `local.reminder_name`) to its value text."""
    body = block[block.index("for_each") :]
    body = body[body.index("{") + 1 :]
    entries: dict[str, str] = {}
    for match in re.finditer(r"\((local\.\w+)\)\s*=\s*(.+)", body):
        entries[match.group(1)] = match.group(2)
        if len(entries) == 2:
            break
    return entries


def _alarm_period(key: str) -> int:
    block = _errors_alarm_block()
    period_line = re.search(r"^\s*period\s*=\s*(.+)$", block, re.MULTILINE)
    assert period_line, "errors alarm has no period"
    value = period_line.group(1).strip()
    if value.isdigit():
        return int(value)
    field = re.fullmatch(r"each\.value\.(\w+)", value)
    assert field, f"unexpected period expression: {value}"
    entry = _for_each_entries(block)[key]
    found = re.search(rf"\b{field.group(1)}\s*=\s*(\d+)", entry)
    assert found, f"{key} has no {field.group(1)}"
    return int(found.group(1))


def test_reminder_alarm_uses_a_one_day_period_so_an_outage_emails_once():
    assert _alarm_period("local.reminder_name") == ONE_DAY_SECONDS


def test_nightly_alarm_keeps_its_five_minute_period():
    assert _alarm_period("local.name") == 300


def test_monthly_budget_counts_only_costs_tagged_project_cadence_not_the_shared_account():
    assert _budget_cost_filters() == [("TagKeyValue", ["user:project$cadence"])]
