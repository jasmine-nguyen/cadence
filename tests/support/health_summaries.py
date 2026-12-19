"""Sample recovery and cycle summaries, shaped like `summarise_recovery`'s and `summarise_cycle`'s results: calm and
poor recovery, and a cycle in its easy window. Made-up values: never real health data."""

CALM_RECOVERY = {"poor": False, "signs": [], "hrv_low_nights": 0, "hrv_nights_with_data": 3,
                 "rhr_above_average_bpm": 0.4, "load_ratio": 0.9, "easy_days": 3}
POOR_RECOVERY = {"poor": True, "signs": ["hrv_low", "load_ratio_high"], "hrv_low_nights": 2,
                 "hrv_nights_with_data": 3, "rhr_above_average_bpm": 6.3, "load_ratio": 1.87, "easy_days": 3}
LUTEAL_CYCLE = {"phase": "luteal", "period_expected_in_days": 2, "easy_days": 3}
