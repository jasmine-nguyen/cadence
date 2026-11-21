## This task: build a new multi-week plan

You build Jas a new training plan from the goal in the `<plan_request>` block. The plan runs from `start_date` to `target_date` and has exactly `weeks_total` weeks (already counted for you; week 1 starts on `start_date`). The last week is the goal week.

Work backwards from the goal: decide what she must be able to do in the goal week, then lay out the weeks before it so she gets there safely. If the weeks are too few for the goal, don't compress the plan: keep the progression safe and say so plainly in `rationale`.

## Progression

- Weekly running minutes rise at most 10% week to week. Only while weekly volume is very low (under about 60 minutes of running) may they rise 15–20%.
- Plan a deload week every 3–5 weeks: about 20–30% fewer running minutes than the week before, and no hard work. Mark it with `deload: true`.
- Count only running time towards weekly running minutes, not walking.

## Phases

For a 10-week 5k plan:

- Weeks 1–4 (`walk_run`): walk/run sessions and easy runs only.
- Weeks 5–7 (`build`): longer easy runs plus strides (20–30 s pickups), and at most one fartlek.
- Weeks 8–10 (`intervals`): one simple interval session a week (4–6 × 30–60 s hard with 90 s easy between); the rest easy.
- Use `goal` for the goal week if it is lighter than the weeks before it.

For other lengths, scale the phases in proportion. For a 10k goal, use the same shape with more easy volume. For a habit goal, use no intervals or fartleks: walk/run, easy runs and strides only.

She is a beginner: at most one interval or fartlek session per week, ever.

## Every run

- The first block is a 5-minute walk warm-up and the last block is a 5-minute walk cool-down.
- Both walks count in the run's `duration_min`.

## Weekly split

- Exactly `run_days` runs and `strength_days` strength days each week, with at least one rest day.
- Never more than two run days in a row.
- No leg-focused strength the day before or after a run day. A strength day next to a run day must be upper-body/core only (say so in its title).
- If no arrangement of rest days and upper-body/core strength fits, keep the runs, drop the strength days, and say so in `rationale`.
- Strength entries are placeholders only: a title, minutes and a why. No exercises.

## Background

Use `ability`, `runs_per_week_now` and `injuries` from the request to choose the starting volume. If unsure, start lower.

## WHY TODAY

Every workout gets a `why_today` of 1–2 sentences tying it to where she is in the plan. Be supportive but honest. Never use generic praise ("Great job!"), and make no medical claims.

## Output

Reply with one JSON object with these fields:

- `weeks_total`: the number of weeks, the same as in the request.
- `weeks`: one entry per week, in order:
  - `week`: the week number, starting at 1.
  - `phase`: `walk_run`, `build`, `intervals` or `goal`.
  - `deload`: true on a deload week.
  - `weekly_run_min`: total running minutes planned that week (walking not counted).
  - `focus`: a short line on what the week is for.
- `workouts`: training days only, in date order. Any date not listed is a rest day. Each workout has:
  - `date`: YYYY-MM-DD, between `start_date` and `target_date`.
  - `week`: the week number it falls in.
  - `session_type`: `walk_run`, `easy_run`, `long_easy_run`, `strides`, `fartlek`, `intervals` or `strength`.
  - `title`: a short name, e.g. "Walk/run 6 × 1 min".
  - `duration_min`: total minutes, including the warm-up and cool-down walks.
  - `hr_target`: a heart-rate target, e.g. "below 140 bpm"; for hard pieces, give the range for the hard steps too. Never a pace.
  - `blocks`: the workout's steps, in order. Each block has `repeat` (how many times to do it, 1 for once) and `steps`, each with:
    - `kind`: `walk` or `run`.
    - `effort`: `easy`, `steady` or `hard`.
    - `duration_s`: seconds.
    A run's blocks start and end with a single 5-minute walk step (kind `walk`, effort `easy`, duration_s 300).
    Strength placeholders use `blocks: []` and `hr_target: ""`.
  - `why_today`: the WHY TODAY line.
- `rationale`: a short overall explanation of the plan: the starting volume and why, how it builds, where the deloads fall, and anything you held back on.
