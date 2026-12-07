# Cadence

A personal running coach that adjusts the plan when life happens. Runna can't do this.

- **Makes a plan** when you set a goal, such as building up to a 5k.
- **Checks every night** at 22:00 whether today went to plan, and how you've recovered (HRV and resting heart rate).
- **Adjusts the next few days** only when something calls for it: a missed run, poor recovery, being sick, or your period coming up (you tell the app).
- **Sends workouts to your COROS watch**, so you just press start.

## How it works

```
COROS watch data ──▶ nightly check (AWS) ──▶ needs a change? ──no──▶ nothing
                                                   │
                                                  yes
                                                   ▼
                                          Claude adjusts the plan ──▶ COROS calendar
```

## Tech stack

| Part | Built with |
| --- | --- |
| Phone app | React Native (Expo), iOS |
| Nightly job | Python on AWS Lambda, run by EventBridge Scheduler |
| Coaching | Claude API, called only for new plans and adjustments |
| Watch data | COROS via `coros-mcp`: activities, sleep-HRV, resting HR, training load, calendar |
| Data | Turso (SQLite) |
| Infrastructure | Terraform; secrets in AWS Secrets Manager |

## Repo layout

```
app/, src/   phone app (screens, components, state, theme)
backend/     nightly job and planner (runs locally without AWS)
infra/       Terraform
tests/       Python tests
```

## Getting started

```bash
npm install && npx expo start        # phone app (press i for the iOS simulator)
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m pytest  # backend tests (setup: see CLAUDE.md)
npm test                             # app tests
```

The app's server address and login IDs live in `app.json` (`expo.extra.cadence`), copied from `terraform -chdir=infra/main output` (`api_url`, `user_pool_id`, `user_pool_client_id`). None is secret.

Decision records live in Jas's private Obsidian vault (`projects/cadence/adr/`); the backlog is in Linear. Agent and contributor notes are in [`AGENTS.md`](./AGENTS.md).
