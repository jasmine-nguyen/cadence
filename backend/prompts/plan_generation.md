## This task: build a new multi-week plan

You build the athlete a new training plan from the goal in the `<plan_request>` block. The plan runs from `first_day` (the first day she trains) to `target_date` and has exactly `weeks_total` weeks (already counted for you). Weeks run Monday to Sunday: `start_date` is the Monday of week 1, so when `first_day` isn't a Monday, week 1 is short (only `first_day` to that Sunday). The last week is the goal week.

Work backwards from the goal: decide what she must be able to do in the goal week, then lay out the weeks before it so she gets there safely. If the weeks are too few for the goal, don't compress the plan: keep the progression safe and say so plainly in `rationale`.

## Progression

`progression` says what matters most to her right now, and sets how fast the plan rises. Code checks these limits:

- `balanced`: weekly running minutes rise at most 10% week to week. Only while weekly volume is very low (under about 60 minutes of running) may they rise 15–20%.
- `goal_date` (reach the goal by the date): the same limits as `balanced`, and progress close to them, so she arrives ready for the goal week.
- `habit` (showing up matters more than reaching the goal fast): a gentle ramp.
  - Weekly running minutes rise at most 5% week to week, or 10% while a week is under 60 minutes of running.
  - Every 3rd week (weeks 3, 6, 9, …) is a hold week: no more running minutes than the week before. A deload week may also be a hold week.
  - The week's longest run grows at most 5 minutes a week, in running minutes and in `duration_min` (interval sessions' walk recoveries aside).
  - If the weeks are too few for the goal at this pace, keep the pace and say so plainly in `rationale`.
- Any `progression`: when `max_run_min` is set, no run's total minutes (from its blocks, warm-up and cool-down walks and walk breaks included) go over it. When it is null there is no cap.
- Plan a deload week every 3–5 weeks: about 20–30% fewer running minutes than the week before, and no hard work. Mark it with `deload: true`.
- Count only running time towards weekly running minutes, not walking.
- Starting points for the middle weeks (after the walk-run weeks, before the goal week): weekday easy runs about 25 minutes and the week's long easy run about 40 minutes, as `duration_min` (the warm-up and cool-down walks included). These are preferences: the `progression` limits above (the 10% rise, or `habit`'s gentler one), `max_run_min` and the phases below come first, so reach them gradually and never sooner than those limits allow. A habit goal may stay shorter.

## Phases

For a 10-week 5k plan:

- Weeks 1–4 (`walk_run`): walk-run sessions and easy runs only.
- Weeks 5–7 (`build`): longer easy runs plus strides (20–30 s pickups), and at most one fartlek.
- Weeks 8–10 (`intervals`): one simple interval session a week (4–6 × 30–60 s hard with 90 s easy between); the rest easy.
- Use `goal` for the goal week if it is lighter than the weeks before it.

For other lengths, scale the phases in proportion. For a 10k goal, use the same shape with more easy volume. For a habit goal, use no intervals or fartleks: walk-run, easy runs and strides only.

She is a beginner: at most one interval or fartlek session per week, ever.

## 5-minute benchmark

A short, repeatable effort to see progress. It is allowed in every phase, including walk_run weeks.

- In every even week (2, 4, 6, …), one of the `run_days` runs is a benchmark (`session_type` `benchmark`), titled exactly "5-min benchmark". It replaces a run; it is not an extra day.
- Never in the goal week. In a deload week, move it to the next non-deload week, and keep at least one full week between benchmarks after that (never two benchmarks in back-to-back weeks).
- Never the day after an interval or fartlek session, and never on the week's long easy run. Prefer the first run after a rest day.
- Blocks, the same shape every time so results compare: the 5-minute warm-up walk, a few minutes of easy running or walking, one single 5-minute step on its own (kind `run`, effort `steady`, duration_s 300), easy running or walking, then the 5-minute cool-down walk. The 5-minute step must be its own step so the watch records it as its own lap.
- The 5-minute step is a best comfortable effort: run as much of it as you comfortably can, walk if you need to, not a sprint.
- `hr_target`: an easy target for the rest of the run, and for the 5-minute step a ceiling no higher than `heart_rate.lthr_bpm` (her LTHR); with `heart_rate` null, "comfortably hard" for that step. Never a pace.
- The 5 steady minutes count towards `weekly_run_min`. It is not a hard session, so it doesn't use up the week's one interval or fartlek.
- `why_today` says it is a repeatable check of progress, not a test to push.

## Every run

- The first block is a 5-minute walk warm-up and the last block is a 5-minute walk cool-down.
- Both walks count in the run's `duration_min`.

## Weekly split

Code checks the run and strength counts, two-in-a-row and leg-strength rules below.

- Exactly `run_days` runs and `strength_days` strength days each week, with at least one rest day.
- A short week 1 (`first_day` after `start_date`) holds exactly `first_week_split.run_days` runs and at most `first_week_split.strength_days` strength days. Week 2 builds from week 1 as if its missing runs were added at its shortest run's length, not from week 1's lower total.
- `held_before_start` lists her runs (today's too, only when today is within 2 days before `first_day`) and done strength day in the days just before `first_day` (`date`, `session_type`, and a strength day's `title`; one without "upper" or "core" is a leg day, and only one with `light` true may have an easy run or walk-run beside it). You can't change them, but they count for the two rules below.
- Never more than two run days in a row.
- Leg days are written light. A leg day may have an easy run or walk-run (`easy_run`, `walk_run`) the day before or after it, never any other run (a long run, intervals, fartlek, a benchmark, strides). Prefer a leg day whose next day has no run. At most one leg day a week with a run beside it. Any other strength day next to a run day must be upper body and core only (say so in its title).
- `strength_goal` `tone` means she wants to tone her legs too: when the rules above leave room for it, make one strength day a week a leg day, and put rest and strength days together to make that room. It never adds or drops a run.
- If no arrangement of rest days and upper-body-and-core strength fits, keep the runs, drop the strength days, and say so in `rationale`.
- Strength entries are placeholders only: a title, minutes and a why. No exercises (the strength coach writes them separately).

## Background

Use `ability`, `runs_per_week_now`, `injuries`, `age` and `health_conditions` from the request to choose the starting volume. If unsure, start lower.

- When `age` or a health condition calls for it (e.g. an older age, or a condition that limits effort), progress more gently than the `progression` ceiling and add more rest.
- Never name a health condition or give medical advice in `why_today` or `rationale`; make no medical claims.

## WHY TODAY

Every workout gets a `why_today` of 1–2 sentences tying it to where she is in the plan. Be supportive but honest. Never use generic praise ("Great job!"), and make no medical claims.

## Output

Reply with one JSON object with these fields:

- `weeks_total`: the number of weeks, the same as in the request.
- `weeks`: one entry per week, in order:
  - `week`: the week number, starting at 1.
  - `title`: a 2–4 word name for the week, shown in the app, e.g. "Ease back in", "Build the base", "Run 5K". No medical claims.
  - `phase`: `walk_run`, `build`, `intervals` or `goal`.
  - `deload`: true on a deload week.
  - `weekly_run_min`: total running minutes planned that week (walking not counted).
  - `focus`: a short line on what the week is for.
- `workouts`: training days only, in date order. Any date not listed is a rest day. Each workout has:
  - `date`: YYYY-MM-DD, between `first_day` and `target_date`.
  - `week`: the week number it falls in.
  - `session_type`: `walk_run`, `easy_run`, `long_easy_run`, `strides`, `fartlek`, `intervals`, `benchmark` or `strength`.
  - `title`: a short name, e.g. "Walk-run 6 × 1 min".
  - `duration_min`: total minutes, including the warm-up and cool-down walks.
  - `hr_target`: a heart-rate target from `heart_rate`, e.g. "below <a bpm figure worked out from `heart_rate`> bpm"; for hard pieces, give the range for the hard steps too. With `heart_rate` null, an effort target instead, e.g. "easy, conversational". Never a pace.
  - `blocks`: the workout's steps, in order. Each block has `repeat` (how many times to do it, 1 for once) and `steps`, each with:
    - `kind`: `walk` or `run`.
    - `effort`: `easy`, `steady` or `hard`.
    - `duration_s`: seconds.
    A run's blocks start and end with a single 5-minute walk step (kind `walk`, effort `easy`, duration_s 300).
    Strength placeholders use `blocks: []` and `hr_target: ""`.
  - `why_today`: the WHY TODAY line.
- `rationale`: a short overall explanation of the plan: the starting volume and why, how it builds, where the deloads fall, which weeks have a benchmark, and anything you held back on.
