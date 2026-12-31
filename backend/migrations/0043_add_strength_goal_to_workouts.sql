-- The strength goal (`plans.strength_goal`: running or tone) a strength day's GM2 workout (`steps_json`) was written
-- for, so a goal change rewrites only days written for another goal and copies only a workout of the plan's goal.
-- NULL on runs and walks; on a strength day NULL counts as the plan's goal.
ALTER TABLE workouts ADD COLUMN strength_goal TEXT;

-- Every workout so far was written for its plan's goal: a goal could only be set on a plan with no strength days.
UPDATE workouts SET strength_goal = (SELECT plans.strength_goal FROM plans WHERE plans.id = workouts.plan_id)
WHERE type = 'strength' AND steps_json IS NOT NULL;
