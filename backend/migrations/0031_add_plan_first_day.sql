-- The day she starts training when she picked one mid-week (backend/plan_generation.py). `start_date` stays week 1's
-- Monday, the anchor every plan week counts from. Null: the plan starts on `start_date`. Additive.
ALTER TABLE plans ADD COLUMN first_day TEXT;
