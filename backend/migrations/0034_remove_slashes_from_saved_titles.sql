-- Saved wording she reads has no slash: "Walk-run", and "and core" in a strength title. Text only: `coros_name` keeps the name each entry already
-- has on the watch, so nothing is re-synced and a run still pairs with its entry.
UPDATE workouts SET title = REPLACE(REPLACE(title, 'Walk/run', 'Walk-run'), 'walk/run', 'walk-run'),
  why_today = REPLACE(REPLACE(why_today, 'Walk/run', 'Walk-run'), 'walk/run', 'walk-run')
  WHERE title LIKE '%walk/run%' OR why_today LIKE '%walk/run%';
UPDATE plan_weeks SET title = REPLACE(REPLACE(title, 'Walk/run', 'Walk-run'), 'walk/run', 'walk-run')
  WHERE title LIKE '%walk/run%';
UPDATE adjustments SET reason = REPLACE(REPLACE(reason, 'Walk/run', 'Walk-run'), 'walk/run', 'walk-run')
  WHERE reason LIKE '%walk/run%';
UPDATE strength_workouts SET title = REPLACE(REPLACE(title, '/core', ' and core'), '/Core', ' and core')
  WHERE title LIKE '%/core%';
