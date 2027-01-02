# Strength research

Where the strength rules come from: two research reports Jas commissioned (January 2027), one on leg strength and one on
upper body, core and the whole week, for recreational runners. Much of the evidence is from trained or male athletes, or is
expert opinion, so the limits lean cautious. Both advise a review by a physio or sports doctor before launch. Both in full, as
one document: [research/strength-training.md](research/strength-training.md).

## The week

- Both strength goals train the legs: 2 leg days a week is the target, 1 the minimum worth having.
- Full body counts as a leg day for every rule.

| Strength days | Support my running | Tone without bulk |
|---|---|---|
| 1 | full body | full body |
| 2 | full body + legs | full body twice |
| 3 | full body + legs + upper and core | the same |
| a leg day has no room | upper and core instead | the same |

- Runs beside a leg day: an easy run may come the day after a light one, at most once a week. A hard or long run may come the
  day before a light one only when the next day is rest. Leg days are never two days in a row.

## A session

Working sets leave out warm-ups and core work. Each ends with about 3 good reps left.

| | Limit |
|---|---|
| Working sets in 20, 30 and 45 min | 8, 12, 18 |
| Leg sets (every leg day is light) | 8, at most 2 an exercise and 4 a muscle |
| Upper body sets a muscle | 6, at most 3 an exercise |
| Core sets | 4 |
| Reps on weights | legs 5 to 15, upper 6 to 15, up to 20 under 5 kg |
| Back and rear shoulder sets | at least as many as chest and front shoulder |

- **Checked in code** (`backend/plan_validation.py`): both tables' limits, and no jumps (jumping jacks aside, as a warm-up), bent-over rows
  or upright rows.
- **Asked of the coach only** (`backend/prompts/strength_plan.md`, `strength_generation.md`): which exercises come first, rep
  ranges and rest for each goal, what goes first when time is short, no leg day in the 3 days before the goal run.
- Nothing she reads promises fewer injuries, faster running, weight loss or a body result: the evidence doesn't support it.

Weights are kg per hand, on two-handle exercises too (confirmed on her 31 December 2026 session). The second report says
the machine shows a two-handed total: that is wrong, and is marked as corrected there.

## Not done yet

- Next weights (`backend/strength_progression.py`) don't follow the report's steps yet: smaller steps, more reps first on
  light weights, lighter after 2 or 4 weeks off a movement.
- Full-size leg sessions (3 sets an exercise) aren't written: every leg day is light.
- One workout per kind is repeated all plan, so "full body twice" is the same session twice.
- No gentler first weeks for someone new to lifting, beyond 2 sets for an exercise she hasn't done.
- Weekly sets a muscle (at most 10) aren't added up across sessions.
- The report would ease by how she feels, not by cycle phase. Cadence eases by phase: Jas's choice, unchanged.
