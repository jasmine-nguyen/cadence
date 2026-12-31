-- Why the nightly check eased a run, for the app only (health data: never logged or sent to the coach or a push).
-- JSON {"from": old session type, "shortened_only": bool, "reasons": [{"reason", "until", ...}]}; NULL: none saved
-- (not eased, or eased before this column).
ALTER TABLE workouts ADD COLUMN ease_reasons TEXT;
