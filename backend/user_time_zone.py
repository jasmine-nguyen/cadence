"""Her time zone (`users.timezone`) and her local date in it. No AWS knowledge, no database."""

from datetime import date, datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Australia/Melbourne"  # the users table's default


def user_zone(timezone_name: str | None) -> ZoneInfo:
    """Her time zone (Melbourne when unset or unknown)."""
    try:
        return ZoneInfo(timezone_name or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo(DEFAULT_TIMEZONE)


def local_today(timezone_name: str | None, now: datetime) -> date:
    """Her local date at `now` (aware; Melbourne when her zone is unset or unknown)."""
    return now.astimezone(user_zone(timezone_name)).date()
