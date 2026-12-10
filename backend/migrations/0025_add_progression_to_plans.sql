-- How fast a plan ramps ("What matters most right now?" in onboarding); rules in backend/plan_validation.py.
-- Plans made before this read as balanced.
ALTER TABLE plans ADD COLUMN progression TEXT NOT NULL DEFAULT 'balanced'
    CHECK (progression IN ('habit', 'balanced', 'goal_date'));
-- The longest any run may be, in whole minutes ("My runs should never be longer than __ min"). Null: no cap.
ALTER TABLE plans ADD COLUMN max_run_min INTEGER CHECK (max_run_min BETWEEN 20 AND 180);
