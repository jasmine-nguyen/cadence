# Running plan research

Where the running plan's limits come from: a research report Jas commissioned (January 2027) on beginner 5K, 10K and
habit plans. Most of the evidence is weak or expert opinion, and the main single-run study was of experienced, mostly
male runners, so the limits lean cautious. The report advises a review by a sports doctor or physio before launch.
In full: [research/running-plans.md](research/running-plans.md).

Running minutes only, walks left out. Where two limits are given, whichever allows more.

| | Go gently | Balanced | By the date |
|---|---|---|---|
| One run, past the longest of the last 30 days | 10% or 3 min | 10% or 5 min | 10% or 5 min |
| A week, past the last full week | 10% or 5 min | 15% or 8 min | 20% or 10 min |
| An easier week at least every | 3rd week | 4th | 5th |

- **Checked in code** (`backend/plan_validation.py`): the table; at most one new longest run in any 7 days; easier weeks at
  most 80% of the last full week, longest run too, with no intervals or fartlek; no back-to-back runs on up to 3 runs a week.
- **Asked of the coach only** (`backend/prompts/plan_generation.md`): what each goal builds to, starting minutes, the
  walk-run ladder, at most 6 hard minutes a session, goal-week cuts.

## Her own pace

`backend/goal_run.py` works out her easy pace from her last 5 finished easy plan runs (the middle one; the planned walks
taken out at 15 min a km, as COROS gives only the whole run's distance). That sets the goal run's running minutes (5 km for a
5K, about 6.5 km of a run-walk 10K) and what she needs the week before it, for the coach and the goal-date estimate.

## Not done yet

- Without at least 2 finished easy plan runs in the last 60 days her easy pace is a guess (10 min a km); the app doesn't ask.
- A plan without a goal date still gets a fixed length (10 weeks for 5K), even when her pace needs longer.
- The report would replace the 5-min best-effort benchmark with 6 minutes at an easy effort every 4 weeks. Only the
  spacing changed: the saved result and Insights rely on the 5-min step.
- Check-in restart weeks, time off, nightly recovery and cycle easing, heart-rate bands, default plan lengths and health
  screening keep their rules from before the report.
