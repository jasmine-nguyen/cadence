-- plans.days_per_week means run days. Strength days sit beside it; the database refuses only
-- weeks that can't exist (more than 7 days). The coaching rule (at least one rest day) is
-- checked by backend/weekly_split.py.
ALTER TABLE plans ADD COLUMN strength_days_per_week INTEGER NOT NULL DEFAULT 0
  CHECK (strength_days_per_week BETWEEN 0 AND 6
         AND days_per_week + strength_days_per_week <= 7);
