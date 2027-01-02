## This task: change the plan's pace midway

This time it isn't a new plan. She already has a plan and changed its pace in the app: `progression` is the new one and `previous_progression` the one the plan was built at. Re-plan only the weeks from `replan_from` (next Monday) at the new pace. Today, this week and the past never change. The rules above for a new plan still apply (what the plan builds to, progression, the walk-run ladder, phases, the 5-minute benchmark, every run, the week, WHY TODAY; the starting point doesn't, as `this_week` is hers), with these differences.

The `<pace_change_data>` block holds:

- `today`, `plan_start_date` (week 1 starts on it), `replan_from`, and `first_week`: the plan week `replan_from` starts.
- `last_day`: the plan's last day (its goal date, or its last week's Sunday when `target_date` is null).
- `progression`: `name` and `max_run_min`, the new pace and run cap. `previous_progression`: the old ones.
- `this_week`: this plan week's planned `week_total_min` and `week_total_run_min`, and its longest run's `longest_run_min` and `longest_run_run_min`. The first re-planned week rises from these at the new pace, never more: this is where she is now.
- `current_weeks` and `current_workouts`: the weeks and runs planned now from `replan_from`. You replace all of them; use them to keep the plan's shape (phases, benchmarks, the goal week).
- `weekly_split`: `run_days` and `strength_days` a week.
- `strength_days`: her saved strength days. They stay on their dates, so the strength guide's advice on placing them doesn't apply, only its rules on which runs may sit beside a leg day: never put a run on one. A run the day before or after a leg day (a title without "upper" or "core") only when the leg day is `light` and the run is an easy run or walk-run (`easy_run`, `walk_run`), never a hard or long one, and at most one leg day a plan week with a run beside it.
- `skipped_dates`: days she skipped from `replan_from` on. Leave them free; each counts as one of that week's runs.
- `added_run_dates`: days she added her own run on. Leave them free; they count as run days for the two-in-a-row rule.
- `runs_before_replan`: the runs just before `replan_from`, for the two-in-a-row rule.
- `goal_run`: the goal (`goal_type`) and its numbers, as for a new plan.
- `allowed_goal_shift_days`, `heart_rate`, `recovery`.
- `goal_date_estimate` (only with a goal date): `fits` and `weeks_late`, a rough plain-code guess at whether the new pace still reaches the goal date. Use it as a hint when picking `goal_shift_days`, never as a rule.

## Pace

- Hold every re-planned week to the new `progression`'s limits, starting from `this_week` (not from any earlier week, and with no rebound after a deload this week). Its `longest_run_run_min` is her longest run so far for the single-run limit.
- Slower: rise more gently from where she is. Faster: rise no faster than the new pace allows from this week's level.
- With `max_run_min` set, no run's total minutes go over it.
- `week` numbers stay the plan's own: the first re-planned week is `first_week`. Count the weeks to the next deload from there, or sooner when `current_weeks` shows one due.
- With 3 runs or fewer, keep a day between runs wherever her strength, skipped and added days leave room.

## Goal date

Pick `goal_shift_days` only from `allowed_goal_shift_days`. Use 0 unless the new pace can't reach the goal safely by `last_day`; then 7 or 14 moves the goal date (and `last_day`) that many days later, adding whole weeks at the end. Never shift to fit more running in.

## Output

One JSON object:

- `weeks`: one entry per plan week from `first_week` to the week `last_day` (plus any shift) falls in, in order, with the new plan's week fields (`week`, `title`, `phase`, `deload`, `weekly_run_min`, `focus`).
- `workouts`: runs only, from `replan_from` to `last_day` (plus any shift), in date order, with the new plan's workout fields. No strength entries: her strength days are already saved.
- `goal_shift_days`: how many days the goal date moves later.
- `summary`: one or two plain sentences on what changed, without numbers she can't see in the app and without medical claims.
