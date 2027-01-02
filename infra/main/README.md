# infra/main

The main Terraform stack:

- Lambda (arm64, `runtime = "python3.12"`, matching `backend/.python-version`)
  with a raised timeout.
- EventBridge Scheduler at 22:00 `Australia/Melbourne`, which starts
  `cadence-nightly-starter` (`nightly_starter.tf`, same zip, handler
  `backend.handler.nightly_starter_handler`, 60s). The starter invokes
  `cadence-nightly` once per person with an active or paused plan or a stored
  COROS login (async, event `{"source": "schedule", "user_id": …}`), so each
  night has its own 15 minutes and fails alone. Its role writes its logs, reads
  the secret and invokes `cadence-nightly` only; retries are off (a retried
  starter would run nights twice) and it has its own alarm.
- A second schedule, `cadence-results-check` (hourly 06:00–21:00 Melbourne), starts the same Lambdas with
  `{"results_only": true}`: finished runs are marked done, nothing else. Its failures only log.
- IAM for the Lambda.
- Each Lambda's IAM read of only its own keys: one SSM SecureString per key, `/cadence/prod/<KEY>`,
  made by hand, never by Terraform. `parameter_keys` in `main.tf` is the one list; how it works:
  [backend/README.md](../../backend/README.md), "Secrets".
- CloudWatch logs.
- The app's server (`api.tf`): a Cognito user pool (email + password, self
  sign-up open to any email; emailed code for sign-up and password reset; deletion-protected) and its app client (no secret), an HTTP API whose
  single `$default` route has a JWT authorizer, and a second Lambda,
  `cadence-api` (same zip, handler `backend.handler.api_handler`). Outputs
  `api_url`, `user_pool_id` and `user_pool_client_id` aren't secret; the app's
  config needs them (CAD-11). See "App server" in `backend/README.md`.
- The app's plan build (`plan_generation.tf`): a third Lambda,
  `cadence-plan-generation` (same zip, handler
  `backend.handler.plan_generation_handler`, 900s), started asynchronously by
  `cadence-api`, whose role may invoke this one function only. Its own role
  writes its logs and reads the secret, nothing else. Async retries are off
  and a start older than 60 seconds is dropped: each try is a paid Claude call.
  See "App plan generation" in `backend/README.md`. The same Lambda also runs
  the app's missed-runs check-in re-plans (an event with `check_in_id`).
- The daily reminder (`reminder.tf`): a fourth Lambda, `cadence-reminder`
  (same zip, handler `backend.handler.reminder_handler`, 30s), run every 15
  minutes by its own Scheduler schedule in `Australia/Melbourne` (the scheduler
  role invokes it too). Each tick it checks every person and sends the push
  through Expo's push service to each whose reminder time (in their own time
  zone) falls in that quarter hour; one failed push doesn't stop the others. Its role writes its logs and reads
  the secret only. No retries: the next tick is 15 minutes away.
- The sign-up trigger (`sign_up.tf`): a fifth Lambda, `cadence-sign-up` (same zip,
  handler `backend.handler.pre_sign_up_handler`, 5s, Cognito's limit), the user
  pool's pre-sign-up trigger. A pass-through now that sign-up is open; it logs
  the outcome only. Its role writes its logs only; Cognito may invoke it.

- Alerts: an SNS topic emailing Jas, an alarm on failed runs, and a US$5
  monthly Cadence-only budget (see Alerts).

## Lambda code

The Lambda deploys `backend/build/cadence-lambda.zip`. Build it before
`terraform plan` (see `backend/README.md`):

```sh
.venv/bin/python -m backend.lambda_package   # from the repo root
```

The Lambda resource points at it with
`filename = local.lambda_zip` and
`source_code_hash = fileexists(local.lambda_zip) ? filebase64sha256(local.lambda_zip) : null`.
The guard keeps CI's `terraform validate` passing without the gitignored zip;
`terraform plan`/`apply` still need the zip built first. The zip is
deterministic, so unchanged code doesn't redeploy.

## Releases

GitHub releases this stack (`.github/workflows/deploy.yml`):

1. A PR that touches `infra/` or `backend/` (not just `*.md` files, though the
   coach prompts in `backend/prompts/` count) gets a comment, "AWS changes this PR would release". Nothing changes in AWS.
2. Merging it to `main` releases it: GitHub runs the backend tests, builds the
   zip fresh on Linux, applies pending database migrations to Turso
   (`python -m backend.db --require-turso`; a failed one stops the release) and
   runs `terraform apply`. No click needed, and that
   night's 22:00 run uses it. Red tests release nothing (the PR's preview stops too).
   App-only and docs-only merges release nothing.

Read the comment before merging. Check that:

- no secret value appears;
- there's no `vpc_config`;
- both retry settings stay 0;
- the `$default` route keeps `authorization_type = "JWT"` and its authorizer;
- the user pool keeps `deletion_protection = "ACTIVE"`;
- the app client keeps `generate_secret = false`;
- nothing is destroyed or replaced that you didn't expect.

The first CI preview shows a code update to the Lambda even with no backend
change: the zip built on Linux differs from the one built on the Mac.

To check a release worked: the "Release to AWS" job in the Actions run is green,
then run a practice night by hand (payload `{"practice_run": true, "user_id": "<id>"}`, below) and
read its logs: it ends `nightly practice run [ab12cd34]: ok · …`. Never a real night for this: during
the day it saves today's run as missed if it isn't done yet, and can make a paid coach call that stops the 22:00 night
asking the coach.

Migrations: every release applies them to Turso with the keys in `/cadence/prod/TURSO_DATABASE_URL`
and `/cadence/prod/TURSO_AUTH_TOKEN` (step 2 above); the Lambdas themselves never migrate. First time only,
on a new stack: create every `/cadence/prod/<KEY>` parameter by hand
(Secrets section of `backend/README.md`), then create the tables with
`backend.db --require-turso` as in "Releasing by hand" below. A Lambda whose listed key is
missing stops with `secret key missing`: Lambda's disk is read-only, so the
local SQLite fallback can't work there. Set the alert email as the
`CADENCE_ALERT_EMAIL` GitHub secret (it's never committed), and after the first
release click the confirmation link AWS emails: no alert is delivered until
it's clicked.

## If a release fails

The run shows red. A failed `terraform apply` may have applied some changes
before it stopped; the rest keep their old version, and the previous code keeps
running at 22:00 unless the Lambda update itself went through. Check which code
is live and compare it with the `source_code_hash` in the run's output:

```sh
aws lambda get-function --region ap-southeast-2 --function-name cadence-nightly --query Configuration.CodeSha256
```

Fix it by re-running the failed job from the Actions run, or by reverting the
merge (the revert releases the old version). Re-run only if that run is for the
latest commit on `main`: re-running an older one releases its older code over
the newer release. Otherwise revert, or merge a fix.

## Releasing by hand (fallback)

Only when GitHub can't release, and never while a GitHub release is running.
Start from `main` as GitHub has it, and release only that commit:

```sh
git switch main && git pull --ff-only
git fetch origin && test "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" && echo "same as origin/main"
git status --porcelain
```

The second line must print `same as origin/main`: otherwise local `main` holds a
commit GitHub doesn't have (the pull keeps unpushed commits), so stop.
`git status --porcelain` must print nothing: a local change or untracked file
would go out in the zip or the plan. Then run the backend tests as the release
does, and stop if any fail:

```sh
PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring .venv/bin/python -m pytest -q -p no:cacheprovider
```

Red tests on GitHub don't count as "GitHub can't release": GitHub stopped the
release on purpose, so fix the tests and merge instead.

Then build the zip (above), then apply pending migrations to Turso as the release
does, from the repo root (Turso keys in your `.env` win over these, so check
they're prod's or absent):

```sh
reply=$(aws ssm get-parameters --region ap-southeast-2 --names /cadence/prod/TURSO_DATABASE_URL /cadence/prod/TURSO_AUTH_TOKEN --with-decryption --output json)
jq -r '.InvalidParameters[]' <<<"$reply"   # must print nothing
TURSO_DATABASE_URL=$(jq -r '.Parameters[] | select(.Name == "/cadence/prod/TURSO_DATABASE_URL") | .Value' <<<"$reply") \
TURSO_AUTH_TOKEN=$(jq -r '.Parameters[] | select(.Name == "/cadence/prod/TURSO_AUTH_TOKEN") | .Value' <<<"$reply") \
  .venv/bin/python -m backend.db --require-turso
```

It prints `database: turso` then `applied: …` or `up to date`; on an error, stop.
Then `terraform plan` and `terraform apply` from `infra/main`, with the same
checks as the preview comment. Set the alert email in `infra/main/terraform.tfvars` (gitignored), `alert_email = "you@example.com"`,
or `export TF_VAR_alert_email=…`.

## Run it by hand and read the logs

```sh
# Practice night: any time, prints what it would change and writes nothing
AWS_MAX_ATTEMPTS=1 aws lambda invoke --region ap-southeast-2 --cli-read-timeout 0 --function-name cadence-nightly \
  --cli-binary-format raw-in-base64-out --payload '{"practice_run": true, "user_id": "<id>"}' /tmp/out.json && cat /tmp/out.json
# Real night: only after 22:00 Melbourne
AWS_MAX_ATTEMPTS=1 aws lambda invoke --region ap-southeast-2 --cli-read-timeout 0 --function-name cadence-nightly \
  --cli-binary-format raw-in-base64-out --payload '{"user_id": "<id>"}' /tmp/out.json && cat /tmp/out.json
aws logs tail /aws/lambda/cadence-nightly --region ap-southeast-2 --since 10m
```

`<id>` is the person's id from the `users` table (without `user_id` it runs only when there's exactly
one user). A practice run is explained in `backend/README.md`. A real night saves today's results and
can call the coach, so run one only after 22:00 Melbourne (e.g. the failed strength send rerun in
`backend/README.md`); at any other time use a practice run. A night can take up to 15 minutes:
`--cli-read-timeout 0` waits for it and `AWS_MAX_ATTEMPTS=1` stops the CLI retrying, which would start
a second night.
Logs name a person only by the first 8 characters of their id, e.g. `nightly run [ab12cd34]: ok · …`;
the starter's log (`cadence-nightly-starter`) has `nightly starter: started [ab12cd34]` per person.

To check a person's stored Speediance login on Lambda (runs only `speediance-cli login`, no night):

```sh
AWS_MAX_ATTEMPTS=1 aws lambda invoke --region ap-southeast-2 --cli-read-timeout 0 --function-name cadence-nightly \
  --cli-binary-format raw-in-base64-out \
  --payload '{"speediance_login_check": true, "user_id": "<id>"}' /tmp/out.json && cat /tmp/out.json
```

The log says `speediance login check: ok`, or `speediance login check: failed (exit N)`
(2 = Speediance refused the login, 78 = settings missing, e.g. no stored Speediance login) and the invoke shows a function
error, so the alarm may email. The schedule's event never runs it.

A good run returns `{"status": "ok"}` and its log ends with one summary line,
counts only, e.g. `nightly run [ab12cd34]: ok · 1 completed, 0 partial, 1 missed, 0 extra;
planner not needed`. A failed run returns `{"status": "failed"}`, and the log has
one fixed `error: …` line (never secret values) followed by
`nightly run [ab12cd34]: failed` and `nightly run [ab12cd34]: alert sent` (else `alert not sent (TypeName)`
and a function error, so the alarm emails).
Logs are kept 30 days.

## Alerts

- A failed night emails why itself: the nightly Lambda publishes the fixed reasons to the alerts topic
  (`sns:Publish` on that topic only; `CADENCE_SNS_ALERT_TOPIC_ARN`), naming the person by short id, then
  ends without an error so the alarm below stays quiet. See backend/README.md, "Failure email".
- The backstop: an email when a 5-minute window has a nightly invocation error: a time-out, a crash, a failure
  email that couldn't go out, or a failed practice run (alarm `cadence-nightly-errors`).
  The email goes only when the alarm goes into ALARM: failures in back-to-back windows keep it in
  ALARM and send one email, until a window with no failure puts it back to OK. Everyone's night
  starts at 22:00, so several people failing together send one email. The logs name each
  person by short id (`nightly run [ab12cd34]: failed`). No "OK" email follows.
- The daily reminder (`cadence-reminder-errors`) emails at most about once a day: an
  outage that keeps failing sends one email, and the next one comes only after a full
  day with no failures. Its email may arrive later than the nightly alarm's.
- No email when the job doesn't start at all: a deliberate choice.
- Budget: an email when the month's actual Cadence cost goes over US$5. It counts
  only costs tagged `project = cadence` (the account is shared with Abundo), so a
  few untagged charges (tax, account-wide fees) aren't counted. Cost data lags 8–24h.
  The `project` cost allocation tag was activated once in Billing
  (`aws ce update-cost-allocation-tags-status`); if it's ever inactive the budget
  matches nothing and never emails. To check it's still Active:

  ```sh
  aws ce list-cost-allocation-tags --tag-keys project
  ```

- To test the alarm email:

  ```sh
  aws cloudwatch set-alarm-state --region ap-southeast-2 --alarm-name cadence-nightly-errors --state-value ALARM --state-reason test
  ```

## Schedule and daylight saving

EventBridge Scheduler runs `cron(0 22 * * ? *)` in `Australia/Melbourne`, so it
stays at 22:00 local across daylight saving (classic EventBridge cron rules are
UTC-only). To check: open the `cadence-nightly` schedule in the Scheduler
console and confirm the next trigger times read 22:00 AEDT/AEST, e.g. around
2027-04-04, when Melbourne's daylight saving ends.

## Why retries are off

A retried run could write duplicate workouts to COROS. So a failed night is
skipped, the next night catches up, and Jas can run it by hand. Retries are
off in two places: the schedule's retry policy, and the Lambda's own async
retries (Scheduler invokes Lambda asynchronously, and Lambda retries twice by
default).

## No VPC

The job only reaches public endpoints (COROS, Claude, Turso, Parameter
Store). A VPC would need a NAT gateway, about US$45/month.

## Cost

Pennies a month: six Lambdas (each person's night and its starter at 22:00 and for the hourly results check, the
reminder every 15 minutes, the app's server, plan builds and check-ins, the
sign-up trigger), three schedules, 30 days of logs.
The parameter is free (standard tier); the alarm is about US$0.10/month. SNS email
and the first two budgets are free.

## State

State lives in the bucket created by `infra/bootstrap` (run that first), under
the key `main/terraform.tfstate`, in Sydney (`ap-southeast-2`). The backend is
written out in full in `versions.tf`, so no extra flags are needed:

```sh
cd infra/main
terraform init
```

Locking is S3 native (`use_lockfile = true`): while a run holds the lock there's
a `main/terraform.tfstate.tflock` object next to the state, removed when the run
ends. No DynamoDB table.

## IAM for whoever runs Terraform

GitHub uses the preview and release roles from `infra/bootstrap` (see its
README for exactly what each can reach). Someone releasing by hand needs, for
the state alone (on top of what the resources themselves need):

- `s3:ListBucket` on the bucket.
- `s3:GetObject`, `s3:PutObject` on `main/terraform.tfstate`.
- `s3:GetObject`, `s3:PutObject`, `s3:DeleteObject` on
  `main/terraform.tfstate.tflock`.

The alerts also need SNS topic and subscription (`sns:*` on the topic),
CloudWatch alarm (`cloudwatch:PutMetricAlarm`, `DescribeAlarms`,
`DeleteAlarms`, tagging) and Budgets (`budgets:*Budget*`) permissions.

`.terraform.lock.hcl` is committed; state, `.terraform/` and `*.tfvars` are
gitignored.

CI (`.github/workflows/terraform-checks.yml`) runs `fmt -check` and
`init -backend=false` + `validate` on every PR that touches `infra/`.
`.github/workflows/deploy.yml` previews and releases (see Releases).
