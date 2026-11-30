"""Her Units setting ('km' or 'mi') and distances in it. Stored distances stay km; only text converts."""

from backend.db import Database
from backend.run_splits import KM_PER_MILE


def read_units(database: Database, user_id: str) -> str:
    """Her saved Units setting, 'km' without a users row (the column's default)."""
    rows = database.execute("SELECT units FROM users WHERE id = ?", (user_id,))
    return rows[0]["units"] if rows and rows[0]["units"] else "km"


def in_units(km: float, units: str) -> float:
    """`km` in her units."""
    return km / KM_PER_MILE if units == "mi" else km
