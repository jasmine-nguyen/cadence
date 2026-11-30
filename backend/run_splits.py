"""Cutting a run into equal-length splits (per km for the watch's saved splits, per mile for the app)."""

KM_PER_MILE = 1.609344


def cut_into_splits(pieces: list[tuple[float, float]], split_km: float) -> list[tuple[float, float]]:
    """Consecutive (km, seconds) pieces cut into (km, seconds) splits of `split_km`, plus a shorter last one.

    A piece a split ends inside shares its time out by distance. A last piece under 0.005 km is dropped.
    Rounding is left to callers.
    """
    # shortcut: assumes an even pace inside each piece; good enough for laps of a few minutes or 1 km.
    splits, km, seconds = [], 0.0, 0.0
    for piece_km, piece_s in pieces:
        pace = piece_s / piece_km
        while km + piece_km >= split_km - 1e-9:
            share = split_km - km
            splits.append((split_km, seconds + share * pace))
            piece_km -= share
            km, seconds = 0.0, 0.0
        km, seconds = km + piece_km, seconds + piece_km * pace
    if round(km, 2) > 0:
        splits.append((km, seconds))
    return splits
