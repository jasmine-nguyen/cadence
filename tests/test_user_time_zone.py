"""Seam: `local_today(timezone_name, now)`: her local date at an aware instant, Melbourne when her zone is unset or
unknown."""

from datetime import date, datetime, timezone

import pytest

from backend.user_time_zone import local_today

# 14:30 UTC on Tue 24 Nov is already Wed 25 Nov in Melbourne.
NOW = datetime(2026, 11, 24, 14, 30, tzinfo=timezone.utc)


@pytest.mark.parametrize("zone, today", [
    ("UTC", date(2026, 11, 24)), ("Australia/Melbourne", date(2026, 11, 25)),
    (None, date(2026, 11, 25)), ("Not/AZone", date(2026, 11, 25)), ("", date(2026, 11, 25))])
def test_local_today_is_her_date_in_her_zone_and_melbourne_when_unset_or_unknown(zone, today):
    assert local_today(zone, NOW) == today
