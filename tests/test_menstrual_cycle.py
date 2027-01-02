"""Her period starts and the cycle maths (`backend/menstrual_cycle.py`).

Seam: `summarise_cycle(starts, today)`, pure: her logged starts (as `read_period_starts` returns them) in, only
the phase, the days to her next period and (inside the easing window) `easy_days` out. Never a date.
"""

from datetime import date, datetime, timedelta, timezone

import pytest

TODAY = date(2026, 12, 3)


def _starts(*days_back):
    """Logged starts `days_back` days before TODAY (negative: a future day), newest first, shaped like the reads."""
    days = sorted((TODAY - timedelta(days=back) for back in days_back), reverse=True)
    return [{"id": f"start-{index}", "date": day.isoformat()} for index, day in enumerate(days)]


def _cycle(phase, expected_in, eased=False):
    return {"phase": phase, "period_expected_in_days": expected_in, **({"easy_days": 3} if eased else {})}


CYCLES = {
    # (days back of each logged start, the summary)
    "no starts logged: nothing to say": ((), None),
    "one start, 28-day default: period expected in 3, late luteal is eased": ((25,), _cycle("luteal", 3, True)),
    "one start, period expected in 4: luteal but not eased yet": ((24,), _cycle("luteal", 4)),
    "expected in 14: the luteal phase starts": ((14,), _cycle("luteal", 14)),
    "expected in 18: follicular": ((10,), _cycle("follicular", 18)),
    "logged today: period day 1 is eased": ((0,), _cycle("period", 28, True)),
    "period day 2 is eased": ((1,), _cycle("period", 27, True)),
    "period day 3: still her period, no longer eased": ((2,), _cycle("period", 26)),
    "two starts 32 days apart: her own length, expected in 2": ((62, 30), _cycle("luteal", 2, True)),
    "a 60-day gap is ignored, her 30-day gap counts: expected in 5": ((115, 55, 25), _cycle("luteal", 5)),
    "only a 14-day gap: ignored, so the 28-day default": ((39, 25), _cycle("luteal", 3, True)),
    "a future start is ignored": ((-3, 25), _cycle("luteal", 3, True)),
    "late by 2 days: expected now, still eased": ((30,), _cycle("luteal", 0, True)),
    "late by 5 days: still summarised": ((33,), _cycle("luteal", 0, True)),
    "late by 6 days: too unsure to say anything": ((34,), None),
}


@pytest.mark.parametrize("days_back, expected", CYCLES.values(), ids=CYCLES)
def test_the_cycle_summary_gives_only_phase_and_days_to_her_next_period_eased_late_luteal_and_period_days_1_2(
    days_back, expected
):
    from backend.menstrual_cycle import summarise_cycle

    assert summarise_cycle(_starts(*days_back), TODAY) == expected


GAP_LIMITS = {
    # [A1] (days back of each logged start, the summary): a gap counts only inside 21-45 days, and only the latest
    # 6 valid gaps make her length.
    "a 45-day gap counts: her length is 45, expected in 20": ((70, 25), _cycle("follicular", 20)),
    "a 46-day gap is ignored: the 28-day default": ((71, 25), _cycle("luteal", 3, True)),
    "a 21-day gap counts: her length is 21, expected in 11": ((31, 10), _cycle("luteal", 11)),
    "a 20-day gap is ignored: the 28-day default": ((30, 10), _cycle("follicular", 18)),
    "an older 40-day gap beyond the latest 6 doesn't count: 30 days, expected in 3": (
        (247, 207, 177, 147, 117, 87, 57, 27), _cycle("luteal", 3, True)),
}


@pytest.mark.parametrize("days_back, expected", GAP_LIMITS.values(), ids=GAP_LIMITS)
def test_her_cycle_length_counts_only_gaps_of_21_to_45_days_and_only_her_latest_6(days_back, expected):
    from backend.menstrual_cycle import summarise_cycle

    assert summarise_cycle(_starts(*days_back), TODAY) == expected


def _saved_starts(database, user_id):
    rows = database.execute("SELECT start_date, source FROM period_starts WHERE user_id = ? ORDER BY start_date",
                            (user_id,))
    return [(row["start_date"], row["source"]) for row in rows]


def _her_saved_starts(database, period_source, starts):
    """Her user row with `period_source` and `starts` [(day, source)] saved; returns her id."""
    from backend import db
    from tests.support.core_rows import new_id, user_row

    db.apply_migrations(database)
    user_id = new_id()
    database.batch([user_row(user_id),
                    ("UPDATE users SET period_source = ? WHERE id = ?", (period_source, user_id))] + [
        ("INSERT INTO period_starts (id, user_id, start_date, created_at, source) VALUES (?, ?, ?, ?, ?)",
         (new_id(), user_id, day, "2026-01-01T00:00:00+00:00", source)) for day, source in starts])
    return user_id


WINDOW_START = TODAY - timedelta(days=365)  # 3 Dec 2025
NOW = datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc)


def test_a_health_sync_replaces_a_hand_start_up_to_7_days_after_a_health_day_and_follows_health_from_the_window_edge(
    backend_db,
):
    # [A1] [A2] Health says 2 Nov. Hand starts 7 days after (same period) and 8 days after (another period); Health
    # starts no longer in the list on the window's first day (followed) and the day before it (older: kept).
    from backend.menstrual_cycle import sync_health_starts

    database = backend_db[0]
    user_id = _her_saved_starts(database, "health", [
        ("2026-11-09", "app"), ("2026-11-10", "app"), ("2025-12-03", "health"), ("2025-12-02", "health")])

    sync_health_starts(database, user_id, [date(2026, 11, 2)], WINDOW_START, NOW)

    assert _saved_starts(database, user_id) == [
        ("2025-12-02", "health"), ("2026-11-02", "health"), ("2026-11-10", "app")]


def test_a_health_sync_that_lands_after_a_disconnect_saves_and_deletes_nothing(backend_db):
    # [A3] The sync's reply check passed, then another phone disconnected before its batch ran.
    from backend.menstrual_cycle import sync_health_starts

    database = backend_db[0]
    before = [("2026-10-01", "health"), ("2026-11-05", "app")]
    user_id = _her_saved_starts(database, "app", before)

    sync_health_starts(database, user_id, [date(2026, 11, 2)], WINDOW_START, NOW)

    assert _saved_starts(database, user_id) == before
