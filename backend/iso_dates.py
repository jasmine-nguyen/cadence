"""Reading `YYYY-MM-DD` dates sent by the app."""

import re
from datetime import date

_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")  # ASCII digits only: fromisoformat takes other forms too


def parse_iso_date(text: str) -> date | None:
    """`YYYY-MM-DD` as a date, or None for anything else."""
    if not _ISO_DATE.fullmatch(text):
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None
