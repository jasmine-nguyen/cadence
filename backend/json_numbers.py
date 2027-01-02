"""Numbers in an outside service's JSON reply, which may hold anything. Kept free of Cadence imports, as the app
server loads it."""

from typing import Any


def number_or_none(value: Any) -> float | None:
    """The value when it's a number (true and false aren't), else None."""
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
