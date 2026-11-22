"""A stand-in for `datetime` whose `now()` is a fixed instant, for monkeypatching a module's clock."""

from datetime import datetime


def frozen_datetime(instant: datetime) -> type[datetime]:
    """Return a `datetime` subclass whose `now(tz)` is `instant` (an aware datetime) seen in `tz`."""

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    return FrozenDatetime
