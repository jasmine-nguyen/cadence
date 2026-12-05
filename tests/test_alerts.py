"""Checks the Lambda error alarms in infra/main/alerts.tf.

There's no Terraform harness in the tests, so this reads the HCL text: the
`errors` alarm's for_each map and its `period` line, resolving
`each.value.<field>` against each key's map entry.
"""

import re
from pathlib import Path

ALERTS_TF = Path(__file__).resolve().parent.parent / "infra" / "main" / "alerts.tf"
ONE_DAY_SECONDS = 86400


def _errors_alarm_block() -> str:
    text = ALERTS_TF.read_text()
    start = text.index('resource "aws_cloudwatch_metric_alarm" "errors"')
    depth = 0
    for index in range(text.index("{", start), len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return text[start : index + 1]
    raise AssertionError("errors alarm block isn't closed")


def _for_each_entries(block: str) -> dict[str, str]:
    """Maps each for_each key (e.g. `local.reminder_name`) to its value text."""
    body = block[block.index("for_each") :]
    body = body[body.index("{") + 1 :]
    body = body[: body.index("\n  }")]  # the map ends at the for_each's closing brace
    return {match.group(1): match.group(2) for match in re.finditer(r"\((local\.\w+)\)\s*=\s*(.+)", body)}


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


def test_starter_alarm_keeps_a_five_minute_period():
    assert _alarm_period("local.nightly_starter_name") == 300
