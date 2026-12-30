-- Her rating of a done run on the COROS watch's five-step effort scale (NULL: not rated).
ALTER TABLE workouts ADD COLUMN effort_rating TEXT
  CHECK (effort_rating IN ('very_light','light','moderate','hard','max_effort'));

-- Old three-step ratings move across: easy is Light, just right is Moderate, hard is Hard.
UPDATE workouts SET effort_rating = (
  SELECT CASE f.felt WHEN 'easy' THEN 'light' WHEN 'just_right' THEN 'moderate' WHEN 'hard' THEN 'hard' END
  FROM feedback f WHERE f.workout_id = workouts.id)
WHERE id IN (SELECT workout_id FROM feedback);

-- Today's ease-the-plan read counts her hard ratings on every load.
CREATE INDEX workouts_by_user_effort ON workouts(user_id, effort_rating) WHERE effort_rating IS NOT NULL;

-- Release-window bridge: the old server code keeps running for a while and writes only `feedback.felt`, so these copy
-- an old-style rating into `effort_rating`. A rating whose nearest old value already matches is left alone, so an old
-- app re-saving `hard` never turns Max Effort into Hard. Drop both triggers together with `feedback.felt`.
CREATE TRIGGER feedback_felt_sets_effort_rating_on_insert AFTER INSERT ON feedback
BEGIN
  UPDATE workouts
  SET effort_rating = CASE NEW.felt WHEN 'easy' THEN 'light' WHEN 'just_right' THEN 'moderate' ELSE 'hard' END
  WHERE id = NEW.workout_id
    AND (effort_rating IS NULL OR CASE effort_rating WHEN 'very_light' THEN 'easy' WHEN 'light' THEN 'easy'
         WHEN 'moderate' THEN 'just_right' ELSE 'hard' END <> NEW.felt);
END;

CREATE TRIGGER feedback_felt_sets_effort_rating_on_update AFTER UPDATE OF felt ON feedback
BEGIN
  UPDATE workouts
  SET effort_rating = CASE NEW.felt WHEN 'easy' THEN 'light' WHEN 'just_right' THEN 'moderate' ELSE 'hard' END
  WHERE id = NEW.workout_id
    AND (effort_rating IS NULL OR CASE effort_rating WHEN 'very_light' THEN 'easy' WHEN 'light' THEN 'easy'
         WHEN 'moderate' THEN 'just_right' ELSE 'hard' END <> NEW.felt);
END;
