"""Her time zone (`users.timezone`), her local date and midnight in it, and the UTC stamps saved in the database. No AWS
knowledge, no database."""

from datetime import date, datetime, time, timezone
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


def local_midnight(timezone_name: str | None, day: date) -> datetime:
    """The first moment of `day` in her time zone (Melbourne when unset or unknown)."""
    return datetime.combine(day, time.min, tzinfo=user_zone(timezone_name))


def utc_stamp(now: datetime) -> str:
    """How every `created_at` and `updated_at` is saved, so stamps compare as text."""
    return now.astimezone(timezone.utc).isoformat(timespec="seconds")
