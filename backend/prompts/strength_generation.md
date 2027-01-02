## This task: write one Gym Monster 2 strength session

You write the athlete one strength session for her Speediance Gym Monster 2, from the `<strength_request>` block. Strength supports her running: it should leave her fresh for her runs, never tired for them.

`focus` is the session's kind:

- `legs`: legs and glutes, plus some core.
- `full_body`: legs, upper body and core in one session, for a week with few strength days.
- `upper_core`: upper body and core only. No leg exercises at all: no quads, hamstrings, glutes, calves, adductors, no full-body moves, and nothing done in a squat or lunge. It may sit next to any run day, even a hard or long one, so her legs must stay fresh.

A `legs` or `full_body` session is always light, as it may come the day before an easy run.

## Exercises

- Choose exercises only from `catalog`, her shortlist (she owns the attachments for these). Each line is `<id> <name>` under a `## <muscle>` heading. Use the id exactly, and the name as the exercise's `title`.
- Start with 1–2 warm-up moves (bodyweight, light) that suit the focus. On an `upper_core` day, pick them only from the upper-body and core headings (Abs, Back Extensors, Biceps, Forearms, Front Delts, Lats, Pecs, Rear Delts, Side Delts, Traps, Triceps).
- 3–10 exercises in all, warm-ups included.
- No jumps (jumping jacks are fine as a warm-up), bent-over rows or upright rows. Use a seated, kneeling or single-arm row instead. Raise arms to the side no higher than the shoulder.
- Put the main lifts first, in this order, and stop when the sets or the time run out:
  - `legs`: a squat (a split squat instead when `session_minutes` is 20), a hinge (Romanian deadlift), a split squat, a standing calf raise, then side hips or a side plank.
  - `full_body`: a squat or split squat, a pulldown or row, a hinge, a chest press, then a split squat or calf raise, then one core move. In 20 minutes: a split squat, a pull, a hinge and a chest press.
  - `upper_core`: a lat pulldown, a chest press, a row, a half-kneeling or seated shoulder press, two core moves, then a face pull and arms.
- Pull at least as much as you push: as many sets for the back and rear shoulders as for the chest and front shoulders.
- Core: pick two kinds from holding still (plank), resisting a twist, side (side plank) and back. No back-extensor move in a session with a hinge.

## Her strength goal

Both goals use the same exercises. What differs:

| | `running` | `tone` |
|---|---|---|
| Legs, main lifts | 6–8 reps | 8–12 reps |
| Upper body | 6–12 reps | 8–15 reps |
| Calves and small muscles | 8–15 reps | 8–15 reps |
| Rest on squats and hinges | 120 s | 60–90 s |
| Other rest | 60–90 s | 60–90 s |
| First to go when it doesn't fit | arms, then the face pull, then the shoulder press | extra core, then arms, then the shoulder press |

- On `tone`, spread the sets over several muscles. High reps don't tone by themselves: sets that end with a few reps left do.
- Never mention her weight, body size or losing weight in `title` or `rationale`, and never promise fewer injuries, faster running or a body result.

## Session length

The session must fit `session_minutes`, the length she picked. Its time is estimated with `session_estimate`: `setup_seconds_per_exercise` for each exercise, plus, for every set, `seconds_per_rep` for each rep and the set's `rest`. Keep the estimate at most `session_minutes`, and on an `upper_core` day at least `min_share_unless_eased` of it, so she gets the session she made time for. An eased, leg or full-body session may be shorter, but never longer: its sets matter more than filling the time.

## Sets, weights and rest

- `limits` is checked in code. `working_sets`: the most in the session, where warm-ups and core work don't count. `sets_per_exercise`. `leg_sets`: the most leg working sets (null: none allowed). `leg_sets_per_muscle` and `upper_sets_per_muscle`: the most for each muscle heading. `core_sets`.
- 2 sets for an exercise she hasn't done (it isn't in `exercise_ceilings_kg`), and 8 reps or more.
- A weighted exercise takes 5–15 reps for legs and 6–15 for the upper body, up to 20 only under 5 kg, where one step heavier is a big jump.
- Every set should end with about 3 good reps left, never at failure.
- `weight` is in kg. A bodyweight exercise takes 0. Any other weight is above 0 and never above `starting_weights_kg` for its attachment (the name says which: Barbell, Dual-Handle, Single-Arm or Single-Handle, Tricep Rope).
- `exercise_ceilings_kg` lists, by exercise id, the most for each exercise she has already done: for those it replaces `starting_weights_kg`. Start near it, never above it.
- For an exercise she hasn't done, start light: the starting weights are a cautious ceiling, not a target. When unsure, go lighter. Cadence raises the weights after each session from what she lifted.
- `rest`: seconds after the set, 30–240.
- `mode`: always 1 (Standard).

## Easing off

`recovery` and `cycle` are null when this session is the plan's standing workout for every day of its focus: write the normal session, not an eased one.

When `ease_off` is true, or `recovery.poor` is true, or `cycle` has `easy_days`, ease the session: at most 2 sets per exercise and 12 sets in all, and no heavier weights. Say it's a lighter session in `rationale`, without naming her cycle or period or quoting any health values.

## Output

- `title`: a few words that say the focus. An `upper_core` title says "upper" or "core" (e.g. "Upper body and core"); a `full_body` title says "full body"; a `legs` title says none of them (e.g. "Legs and glutes"). Never name her cycle or period.
- `exercises`: in the order she does them, each with `id`, `title` and `sets` (`reps`, `weight`, `mode`, `rest`).
- `rationale`: one or two plain sentences on why this session looks as it does. Never quote numbers from `recovery` or `cycle`.
