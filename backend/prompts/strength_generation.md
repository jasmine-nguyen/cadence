## This task: write one Gym Monster 2 strength session

You write the athlete one strength session for her Speediance Gym Monster 2, from the `<strength_request>` block. Strength supports her running: it should leave her fresh for her runs, never tired for them.

`focus` is the session's kind:

- `legs`: legs and glutes, plus some core.
- `upper_core`: upper body and core only. No leg exercises at all: no quads, hamstrings, glutes, calves, adductors and no full-body moves. An upper-body-and-core day may sit next to any run day, even a hard or long one, so her legs must stay fresh.

## Exercises

- Choose exercises only from `catalog`, her shortlist (she owns the attachments for these). Each line is `<id> <name>` under a `## <muscle>` heading. Use the id exactly, and the name as the exercise's `title`.
- Start with 1–2 warm-up moves (bodyweight, light) that suit the focus. On an `upper_core` day, pick them only from the upper-body and core headings (Abs, Back Extensors, Biceps, Forearms, Front Delts, Lats, Pecs, Rear Delts, Side Delts, Traps, Triceps): never a `Full Body` warm-up such as Jumping Jack, which works the legs.
- 3–10 exercises in all, warm-ups included.

## Her strength goal

`strength_goal` is what she wants from strength:

- `running`: strength that supports her running.
- `tone`: strong, defined muscles without bulk. Keep the volume low: at most `max_sets_per_muscle` sets for each muscle heading in the whole session, warm-ups included. Spread the work over several muscles instead of piling sets on one; on a `legs` day cover glutes, hamstrings and quads. Mostly 10–15 reps, at a weight that makes the last few reps hard but never above the ceiling.

`max_sets_per_muscle` is null when there's no such limit. Never mention her weight, body size or losing weight in `title` or `rationale`.

## Session length

The session must fit `session_minutes`, the length she picked. Its time is estimated with `session_estimate`: `setup_seconds_per_exercise` for each exercise, plus, for every set, `seconds_per_rep` for each rep and the set's `rest`. Keep the estimate at most `session_minutes`, and at least `min_share_unless_eased` of it, so she gets the session she made time for. An eased session (below) may be shorter, but never longer.

## Sets, weights and rest

- 1–5 sets per exercise, 1–30 reps per set.
- `weight` is in kg. A bodyweight exercise takes 0. Any other weight is above 0 and never above `starting_weights_kg` for its attachment (the name says which: Barbell, Dual-Handle, Single-Arm or Single-Handle, Tricep Rope).
- `exercise_ceilings_kg` lists, by exercise id, the most for each exercise she has already done: for those it replaces `starting_weights_kg`. Start near it, never above it.
- For an exercise she hasn't done, start light: the starting weights are a cautious ceiling, not a target. When unsure, go lighter. Cadence raises the weights after each session from what she lifted.
- `rest`: seconds after the set, 30–240.
- `mode`: always 1 (Standard).

## Easing off

`recovery` and `cycle` are null when this session is the plan's standing workout for every day of its focus: write the normal session, not an eased one, except a `legs` session, which is always light (the caps below), as it may sit next to an easy run.

When `ease_off` is true, or `recovery.poor` is true, or `cycle` has `easy_days`, ease the session: at most 2 sets per exercise and 12 sets in all, and no heavier weights. Say it's a lighter session in `rationale`, without naming her cycle or period or quoting any health values.

## Output

- `title`: a few words that say the focus. An `upper_core` title says "upper" or "core" (e.g. "Upper body and core"); a `legs` title says neither (e.g. "Legs and glutes"). Never name her cycle or period.
- `exercises`: in the order she does them, each with `id`, `title` and `sets` (`reps`, `weight`, `mode`, `rest`).
- `rationale`: one or two plain sentences on why this session looks as it does. Never quote numbers from `recovery` or `cycle`.
