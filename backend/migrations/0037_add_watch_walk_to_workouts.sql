-- A walk or hike the nightly check saved from the watch (a done one-off; never a planned walk-run session, which is
-- type = 'walk' with this mark 0). No running read counts it: every read of saved runs uses
-- backend/planned_workouts.py's runs_only_sql.
ALTER TABLE workouts ADD COLUMN watch_walk INTEGER NOT NULL DEFAULT 0 CHECK (watch_walk IN (0, 1));
