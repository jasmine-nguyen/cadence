# infra/main

The main Terraform stack:

- Lambda (arm64, `runtime = "python3.12"`, matching `backend/.python-version`)
  with a raised timeout.
- EventBridge Scheduler at 22:00 `Australia/Melbourne`.
- IAM for the Lambda.
- An empty Secrets Manager secret. Values are set via CLI/console, never in
  Terraform, so they stay out of code and state.
- CloudWatch logs.
- Alerts: an SNS topic emailing Jas, an alarm on failed runs, and a US$5
  monthly AWS budget (see Alerts).

## Lambda code

The Lambda deploys `backend/build/cadence-lambda.zip`. Build it before
`terraform plan` (see `backend/README.md`):

```sh
python -m backend.lambda_package   # from the repo root
```

The Lambda resource points at it with
`filename = local.lambda_zip` and
`source_code_hash = fileexists(local.lambda_zip) ? filebase64sha256(local.lambda_zip) : null`.
The guard keeps CI's `terraform validate` passing without the gitignored zip;
`terraform plan`/`apply` still need the zip built first. The zip is
deterministic, so unchanged code doesn't redeploy.

## Apply

1. Build the zip (above). Create the Turso tables from the Mac first
   (`python -m backend.db`, see `backend/README.md`): Lambda runs no migrations.
2. Set the alert email, either in `infra/main/terraform.tfvars` (gitignored):
   `alert_email = "you@example.com"`, or `export TF_VAR_alert_email=…`.
   It's never committed.
3. `terraform plan`: check no secret value appears, there's no `vpc_config`,
   and both retry settings are 0.
4. `terraform apply`, then click the confirmation link AWS emails: no alert
   is delivered until it's clicked.
5. Put the secret value (Secrets section of `backend/README.md`). It must
   include `TURSO_DATABASE_URL` and `TURSO_AUTH_TOKEN`: Lambda's disk is
   read-only, so the local SQLite fallback can't work there.

## Run it by hand and read the logs

```sh
aws lambda invoke --function-name cadence-nightly /tmp/out.json && cat /tmp/out.json
aws logs tail /aws/lambda/cadence-nightly --since 10m
```

A good run returns `{"status": "ok"}` and its log ends with one summary line,
counts only, e.g. `nightly run: ok · 1 completed, 0 partial, 1 missed, 0 extra;
planner not needed`. A failed run shows as a function error, and the log has
one fixed `error: run_nightly: …` line (never secret values) followed by
`nightly run: failed`.
Logs are kept 30 days.

## Alerts

- One email per failed run, timeouts included (alarm `cadence-nightly-errors`).
  No "OK" email follows.
- No email when the job doesn't start at all: a deliberate choice.
- Budget: an email when the month's actual AWS cost goes over US$5 (whole
  account). Cost data lags 8–24h.
- To test the alarm email:

  ```sh
  aws cloudwatch set-alarm-state --alarm-name cadence-nightly-errors --state-value ALARM --state-reason test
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

The job only reaches public endpoints (COROS, Claude, Turso, Secrets
Manager). A VPC would need a NAT gateway, about US$45/month.

## Cost

Pennies a month: one Lambda run a night, one schedule, 30 days of logs.
The secret is about US$0.40/month; the alarm about US$0.10/month. SNS email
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

For the state alone (on top of what the resources themselves need):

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
