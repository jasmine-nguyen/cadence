-- UTC ISO time the coach answered a long-break night for this resume (`app_edit` + `pause` rows only), NULL = not yet.
-- Set by backend/plan_adjustment.py, read by backend/plan_pause.py: the coach is asked once per resume.
ALTER TABLE adjustments ADD COLUMN coach_asked_at TEXT;
