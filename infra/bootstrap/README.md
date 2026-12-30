# infra/bootstrap

One-time Terraform config: the S3 bucket that holds Terraform state for
`infra/main`, in Sydney (`ap-southeast-2`), and the two roles GitHub logs in
with to preview and release it (see GitHub release logins). The bucket has versioning,
Amazon-managed encryption (SSE-S3), all public access blocked, HTTPS-only
access, and old state versions expire after 90 days (the newest 10 are kept).
Locking is native S3 locking (`use_lockfile = true` in `infra/main`), no DynamoDB.

This config keeps **local state** on purpose: it creates the bucket, so its own
state can't live there.

## Cost

A few cents a month at most: one small state file plus old versions. Creating
the bucket is free.

## Run once, before `infra/main`

```sh
cd infra/bootstrap
terraform init
terraform plan    # S3 and IAM only, in ap-southeast-2, no DynamoDB
terraform apply
terraform output -raw state_bucket_name
```

The output must equal `bucket` in the `backend "s3"` block of
`infra/main/versions.tf`. The name includes the AWS account ID, so it's written
there by hand.

## GitHub release logins

`.github/workflows/deploy.yml` logs in to AWS with GitHub's login token (OIDC),
so no AWS key is stored in GitHub. Two roles:

- **`cadence-github-plan`**, the preview role. Only a PR run can assume it. It
  reads only Cadence's own pieces (the `cadence-*` Lambdas, schedule, roles and
  log groups, the `cadence-*` alert topic,
  alarm and budget, the HTTP APIs, and user pools tagged `project = cadence`)
  and the current state file. An
  explicit deny blocks secret values, log lines, table rows, old state versions,
  every other bucket's files, and any write or delete in S3, so the preview runs
  without taking the state lock. No ReadOnlyAccess: a PR runs the workflow from
  its own branch, so it could print anything the role can read, and the account
  is shared with Abundo.
- **`cadence-github-apply`**, the release role. Only a push to `main` can assume
  it. It gets whole services on every resource (`lambda`, `iam`, `scheduler`,
  `logs`, `s3`, `tag`, `sns`, `cloudwatch`, `budgets`,
  `apigateway`, `cognito-idp`), like Abundo (decision B), so it needs widening
  only when `infra/main` uses a new AWS service. **In practice it is admin of the whole AWS account:**
  with `iam:*` it can give itself any permission, so it can reach every bucket and
  secret, including Abundo's Terraform state (its Google and Apple keys), one step
  from Abundo's bank data. It may read no Secrets Manager value; that deny only
  stops mistakes, since `iam:*` can remove it. Its only key read is
  `ssm:GetParameters` on `/cadence/prod/TURSO_DATABASE_URL` and `/cadence/prod/TURSO_AUTH_TOKEN`, so each
  release can apply database migrations before the new code goes live (plus, until a later
  change deletes it, `ssm:GetParameter` on the old all-in-one `/cadence/prod`, for a reverted release).

Anything that runs in the preview or release job of a `main` run holds that
token. So review a change to any of these as carefully as the preview comment:

- `.github/workflows/deploy.yml`
- `backend/lambda_package.py`
- `backend/requirements.txt`
- `backend/lambda-requirements.txt`
- `backend/db.py` and `backend/secrets.py` (the release runs them to apply migrations)

The build job runs third-party build code (pip builds coros-mcp from git), so
it has no AWS login at all; it hands the zip to the other jobs. Actions in the
jobs that log in are pinned to commit SHAs.

Other notes:

- GitHub's login provider is looked up, not created: Abundo created it, and AWS
  allows only one per URL per account.
- Both login subject forms are trusted (`repo:jasmine-nguyen/cadence:…` and the
  immutable `repo:jasmine-nguyen@14210106/cadence@1301578324:…`), so the login
  works whichever form GitHub sends.
- A new resource type in `infra/main` needs new reads in the preview role's
  policy here; until then its preview goes red (nothing changes in AWS). A new
  AWS service also needs adding to the release role, or its release fails.
- **Apply a change here by hand before merging the PR that needs it.** From
  `~/src/cadence` with that branch checked out: `cd infra/bootstrap`,
  `terraform plan`, `terraform apply`. Until then the PR's preview is red, and
  merging it would fail its release. That order is for adding rights: when a
  change removes rights the release still needs (e.g. to delete what it
  manages), merge and let the release pass first, then apply bootstrap from
  `~/src/cadence` on updated `main`.

### Setting it up

Apply from the main checkout (`~/src/cadence`), where the local state file
lives, not from a worktree:

```sh
cd ~/src/cadence/infra/bootstrap
terraform plan    # 2 roles and their policies; no change to the bucket
terraform apply
gh variable set AWS_PLAN_ROLE_ARN --body "$(terraform output -raw github_plan_role_arn)"
gh variable set AWS_APPLY_ROLE_ARN --body "$(terraform output -raw github_apply_role_arn)"
gh variable set AWS_REGION --body ap-southeast-2
```

These are repository variables, not secrets: role ARNs aren't secret. Until
they're set, the preview job fails at login.

## The local state file

`terraform apply` writes `terraform.tfstate` here. It's gitignored. Back it up
somewhere safe outside git (e.g. a password manager or private drive).

If it's lost, the bucket is fine; re-import it so Terraform manages it again:

```sh
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
BUCKET="cadence-tfstate-${ACCOUNT}-ap-southeast-2"
terraform import aws_s3_bucket.state "$BUCKET"
terraform import aws_s3_bucket_versioning.state "$BUCKET"
terraform import aws_s3_bucket_server_side_encryption_configuration.state "$BUCKET"
terraform import aws_s3_bucket_public_access_block.state "$BUCKET"
terraform import aws_s3_bucket_ownership_controls.state "$BUCKET"
terraform import aws_s3_bucket_policy.state "$BUCKET"
terraform import aws_s3_bucket_lifecycle_configuration.state "$BUCKET"
```

## Destroying

The bucket has `prevent_destroy`, so `terraform destroy` fails on purpose:
deleting it would lose the record of everything `infra/main` manages.

`.terraform.lock.hcl` is committed; state, `.terraform/` and `*.tfvars` are
gitignored.

CI (`.github/workflows/terraform-checks.yml`) runs `fmt -check` and
`init -backend=false` + `validate` on every PR that touches `infra/`.
