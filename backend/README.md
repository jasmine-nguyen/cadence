# backend

The Python nightly job. It runs on AWS Lambda, but all the logic lives in
`run_nightly()` (`nightly.py`), which runs on a Mac with no AWS involved.
`handler.py` (added later) is the only file that knows about Lambda.

## Setup

`backend/.python-version` pins Python 3.12 (a Lambda-supported runtime), but
tools like pyenv only pick it up when your shell is inside `backend/`. So create
the venv with `python3.12` explicitly, from the repo root:

```sh
python3.12 -m venv backend/.venv
backend/.venv/bin/pip install -r backend/requirements.txt
```

`backend/requirements.txt` holds the backend's dependencies only. The root
`requirements.txt` is for the build-graph tooling; don't mix them.

## Run

From the repo root, with the venv's interpreter:

```sh
backend/.venv/bin/python -m backend.nightly
```

## Import gotcha

Always import modules as `backend.x` and run from the repo root. Never put
`backend/` itself on `sys.path`: `backend/secrets.py` would then shadow the
standard library's `secrets` module.

## Secrets

All credentials come from one function, `backend.secrets.get_secrets()`, which
returns a `dict[str, str]`:

- **In AWS:** when the env var `CADENCE_AWS_SECRET_ID` is set, it reads that secret
  from Secrets Manager once and keeps it in memory. Call `clear_cache()` at the
  start of each run, because a warm Lambda keeps memory between runs.
- **On the Mac:** otherwise it reads `.env` in the repo root. Copy
  `.env.example`, then `chmod 600 .env`. `.env` is gitignored.

The secret (`cadence/prod`) is one JSON object with the same keys as `.env`:
`COROS_EMAIL`, `COROS_PASSWORD`, `COROS_REGION`, `CLAUDE_API_KEY`,
`TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, and (pending ADR-007)
`SPEEDIANCE_EMAIL`, `SPEEDIANCE_PASSWORD`, `SPEEDIANCE_REGION`,
`SPEEDIANCE_DEVICE_TYPE`. Terraform creates it empty; set the value yourself:

```sh
aws secretsmanager put-secret-value --secret-id cadence/prod --secret-string file://creds.json
rm creds.json   # creds.json is gitignored, but don't keep it around
```

CAD-81 must set `CADENCE_AWS_SECRET_ID` on the Lambda to the ARN of `cadence/prod`
and allow `secretsmanager:GetSecretValue` on that ARN only (copy
`spikes/cad83_lambda_reachability/main.tf`).

Never log or print the dict. Errors (`SecretsError`) carry no values.

## Database (`db.py`)

`backend.db.connect(get_secrets())` returns the database. It uses Turso whenever
`TURSO_DATABASE_URL` is set, otherwise the local SQLite file
`backend/.data/cadence.db` (gitignored). Both offer the same `execute` and `batch`,
so code written on the Mac runs unchanged on Lambda.

Turso is reached over HTTPS with the standard library (no libsql: it has no arm64
wheel). A `libsql://` URL is rewritten to `https://`; any other non-https URL is
refused. Errors never include the URL or token.

### Turso setup

```sh
turso db create cadence --location syd
turso db show cadence --url             # -> TURSO_DATABASE_URL
turso db tokens create cadence          # -> TURSO_AUTH_TOKEN
```

You can give the token an expiry with `--expiration 90d`; then create a new one
before it runs out and update `.env` and the secret. Put both values in `.env` and
in `cadence/prod` (see Secrets above).

### Migrations and the connection check

Schema changes are numbered SQL files in `backend/migrations/` (rules in its
README). Apply them, and check the connection, from the repo root:

```sh
backend/.venv/bin/python -m backend.db
```

It prints `database: turso` or `database: local`, then the files it applied or
`up to date`, and exits 1 with a fixed message on error.

On Lambda: the package must include `backend/migrations/*.sql`, and the Turso URL
must be in the secret, or the local fallback fails on Lambda's read-only disk.

## Suggest a week (CAD-95)

Reads your COROS data (last 28 days of activities, nightly sleep-HRV, resting
HR, training load, and what's already on the calendar for the next 7 days),
asks Claude for a suggested week (tomorrow plus 6 days) and prints it.
**Nothing is written to COROS.** Sleep isn't used yet.

1. Copy `.env.example` (repo root) to `.env` and fill in `COROS_EMAIL`,
   `COROS_PASSWORD`, `COROS_REGION` (`us`) and `CLAUDE_API_KEY`. Name the
   Claude key `CLAUDE_API_KEY`, never `ANTHROPIC_API_KEY`. `.env` is gitignored.
2. From the repo root:

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring backend/.venv/bin/python -m backend.week_suggestion
```

The keyring setting stops the COROS login trying to use the system keyring.
It exits 0 with the week, or 1 with the stage (`read` or `plan`) and status
(`refusal`, `api_error`, `malformed`, `max_tokens`) if something failed.

**Cost:** roughly US$0.13 per suggested week on Claude Opus 5.5 (an estimate).

To run the same code in AWS, use the `plan` mode of the CAD-83/94 spike test
function: see "CAD-95: suggested week" in `spikes/cad83_lambda_reachability/README.md`.
The week comes back in the invoke response only; the logs keep status, timings and
token counts.

## COROS official server (`coros_official_mcp.py`)

Cycle and sleep data are meant to come from COROS's official MCP server
(`mcp.coros.com`). Its replies turned out to be prose (see "Recorded tools"), so
nothing reads them yet.
`OfficialCorosSession.sign_in(email, password)` logs in with the password
OAuth + PKCE flow, which keeps the phone app logged in. It signs in fresh each
run (about 10 seconds), and tokens stay in memory only: nothing is written to
disk. `call_tool_raw(name, arguments)` returns `{"is_error", "text"}` with the
reply text untouched; the card that reads cycle and sleep data decides how to
parse it. Error messages never include the server's text.

### List the tools (run once)

From the repo root:

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring backend/.venv/bin/python -m backend.coros_official_mcp
```

It prints each tool's name and argument names. Then it shows how the cycle,
sleep and sleep-HRV replies are laid out (key names and type names only, never
values or tokens). It opens JSON wrapped in a JSON string. A reply that isn't
data prints as `not data (text, N chars)`. Afterwards, check that the COROS
phone app is still logged in.

### Recorded tools (Jas, 2026-11-14)

Sign-in worked and the phone app stayed logged in.

**Every read reply is plain human-readable text, not JSON**, even after three
rounds of JSON decoding: `queryMenstruationCycles` about 3218 chars,
`querySleepOverview` 354, `querySleepHrv` 284, `queryRecoveryStatus` 97,
`queryTrainingLoadAssessment` 658, `queryDailyHealthData` 190. Turning these into
typed data means parsing prose, which is fragile and risky (this server once
returned text that read like instructions). So no backend read uses the official
server yet. A separate card decides how to read cycle and sleep data.

Tools, `name(arguments)`:

- Activities: `queryActivityLapData(labelId, sportType)`,
  `queryCustomActivityLapData(endTimestamp, labelId, sportType, startTimestamp)`,
  `getActivityDetail(labelId, sportType)`,
  `querySportRecords(endDate, limit, locationKeyword, maxAveragePace, maxDistanceKm, maxDurationMinutes, minDistanceKm, minDurationMinutes, sportTypeCodes, startDate)`,
  `downloadActivityFitFiles(endDate, labelId, limit, sportType, startDate)`,
  `queryActivityFitFileDownloadUrls(endDate, labelId, limit, sportType, startDate)`
- Health: `queryDailyHealthData(days)`, `querySleepOverview(days, endDate, startDate)`,
  `querySleepHrv(days, endDate, startDate)`, `queryMenstruationCycles(endDay, startDay)`,
  `queryRecoveryStatus()`, `queryTrainingLoadAssessment(days)`,
  `queryFitnessAssessmentOverview()`, `queryAvgHeartRate(days, endDate, startDate)`,
  `queryRestingHeartRate(days)`, `queryStressLevel(days)`,
  `queryHealthCheckTimeSeries(days, endDate, startDate)`,
  `queryStressTimeSeries(days, endDate, startDate)`
- Calendar and workouts: `createScheduledWorkout(course, date)`,
  `queryScheduledWorkoutDetails(date, idInPlan)`,
  `updateScheduledWorkout(course, date, idInPlan)`, `queryTrainingSchedule(endDate, startDate)`,
  `createSingleWorkout(course)`, `queryWorkoutDetails(workoutId)`,
  `queryWorkoutLibrary(courseType, sportType)`, `scheduleWorkout(date, workoutId)`,
  `updateWorkoutDetails(course, workoutId)`
- Training plans: `createTrainingPlan(courseList, phaseInfo, planInfo)`,
  `queryTrainingPlanDetails(endDay, planId, startDay)`,
  `queryTrainingPlanLibrary(cursor, planType, statusList, weeks)`,
  `updateTrainingPlan(courseList, phaseInfo, planInfo)`
- Other: `queryDevices()`, `queryUserInfo()`,
  `uploadRouteFile(fileContent, fileName, routeName, routeType)`

Argument notes: `querySleepOverview` and `querySleepHrv` take `yyyyMMdd` date
strings, counted by wake-up day, and `querySleepHrv` takes at most 7 days.
`queryMenstruationCycles` takes `startDay` and `endDay` as `yyyyMMdd` integers
(default: 30 days back to 365 days ahead). `createScheduledWorkout` and
`updateScheduledWorkout` exist, but run writes stay on coros-mcp so removal finds
what we added. There's no delete tool.

## Add and remove runs (`coros_client.py`)

Writes go through coros-mcp's web login (never the mobile one), with credentials
from `get_secrets()`:

- `schedule_run(creds, day, name, steps)` adds a heart-rate run named
  `Cadence · <name>` on `day` and returns `{date, name, planned_min}`. If that
  name is already on that day, it returns it without writing, so a rerun never
  adds a second copy. Two copies after one add raise `CorosWriteError`.
- `remove_scheduled_workout(creds, day, name)` removes every `Cadence · <name>`
  on `day` and returns how many. Workouts without the `Cadence · ` prefix
  (Runna's, Jas's own) are never matched.

On Lambda, coros-mcp keeps its tokens under `/tmp`.

**Manual check (Mac, once):** schedule a test run 14+ days ahead twice, check
COROS shows one entry, remove it, and check the calendar is clean.
