provider "aws" {
  region = "ap-southeast-2"

  default_tags {
    tags = {
      project    = "cadence"
      managed_by = "terraform-bootstrap"
    }
  }
}

data "aws_caller_identity" "current" {}

locals {
  # Must match the bucket written into infra/main/versions.tf.
  bucket_name = "cadence-tfstate-${data.aws_caller_identity.current.account_id}-ap-southeast-2"
}

resource "aws_s3_bucket" "state" {
  bucket = local.bucket_name

  # Losing this bucket loses Terraform's record of every resource.
  lifecycle {
    prevent_destroy = true
  }
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id

  versioning_configuration {
    status = "Enabled"
  }
}

# Amazon-managed keys (SSE-S3): free, nothing to manage.
resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket = aws_s3_bucket.state.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

data "aws_iam_policy_document" "state" {
  statement {
    sid     = "DenyInsecureTransport"
    effect  = "Deny"
    actions = ["s3:*"]
    resources = [
      aws_s3_bucket.state.arn,
      "${aws_s3_bucket.state.arn}/*",
    ]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "state" {
  bucket = aws_s3_bucket.state.id
  policy = data.aws_iam_policy_document.state.json

  # Apply the public access block first so AWS judges the policy against it.
  depends_on = [aws_s3_bucket_public_access_block.state]
}

# Keep old state versions for recovery, but not forever.
resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket = aws_s3_bucket.state.id

  rule {
    id     = "expire-noncurrent-state"
    status = "Enabled"

    filter {}

    noncurrent_version_expiration {
      noncurrent_days           = 90
      newer_noncurrent_versions = 10
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 7
    }
  }

  depends_on = [aws_s3_bucket_versioning.state]
}

# --- GitHub Actions login --------------------------------------------------------
# GitHub swaps a signed login token for short-lived AWS credentials, so no AWS key is
# stored in GitHub. .github/workflows/deploy.yml assumes the two roles below.

# Abundo created this provider, and AWS allows only one per URL per account, so look
# it up instead of creating a second.
data "aws_iam_openid_connect_provider" "github" {
  url = "https://token.actions.githubusercontent.com"
}

locals {
  account_id = data.aws_caller_identity.current.account_id
  region     = "ap-southeast-2"

  # GitHub mints the login subject in one of two forms: the plain repo name, or the
  # immutable form with the owner and repo ids (this account's GitHub OIDC setting
  # uses use_immutable_subject). Trusting both keeps the login working either way.
  github_sub_prefixes = [
    "repo:jasmine-nguyen/cadence",
    "repo:jasmine-nguyen@14210106/cadence@1301578324",
  ]

  # Must match the backend key in infra/main/versions.tf.
  state_key = "main/terraform.tfstate"

  # What infra/main manages, so the preview role can read only Cadence's own pieces.
  cadence_lambda_arn    = "arn:aws:lambda:${local.region}:${local.account_id}:function:cadence-*"
  cadence_schedule_arn  = "arn:aws:scheduler:${local.region}:${local.account_id}:schedule/default/cadence-*"
  cadence_role_arn      = "arn:aws:iam::${local.account_id}:role/cadence-*"
  cadence_log_group_arn = "arn:aws:logs:${local.region}:${local.account_id}:log-group:/aws/lambda/cadence-*"
  cadence_topic_arn     = "arn:aws:sns:${local.region}:${local.account_id}:cadence-*" # topic and its subscriptions
  cadence_alarm_arn     = "arn:aws:cloudwatch:${local.region}:${local.account_id}:alarm:cadence-*"
  cadence_budget_arn    = "arn:aws:budgets::${local.account_id}:budget/cadence-*"
  # The old all-in-one parameter (created by hand, never by Terraform): kept readable until a later
  # change deletes it, so a reverted release can still run its migrations.
  cadence_prod_parameter_arn = "arn:aws:ssm:${local.region}:${local.account_id}:parameter/cadence/prod"
  # The two per-key parameters the release's migration step reads (/cadence/prod/<KEY>, made by hand).
  cadence_turso_parameter_arns = [
    for key in ["TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"] :
    "arn:aws:ssm:${local.region}:${local.account_id}:parameter/cadence/prod/${key}"
  ]
}

# Who may assume each role: GitHub's login token for this repo, with the subject
# ending in the given suffix (a PR run, or a push to main).
data "aws_iam_policy_document" "github_trust" {
  for_each = {
    plan  = "pull_request"
    apply = "ref:refs/heads/main"
  }

  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]

    principals {
      type        = "Federated"
      identifiers = [data.aws_iam_openid_connect_provider.github.arn]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = [for p in local.github_sub_prefixes : "${p}:${each.value}"]
    }
  }
}

# --- Preview role: assumed by PR runs, reads Cadence only ----------------------------

# Trust is pinned to the pull_request subject, so only a PR run can assume it.
resource "aws_iam_role" "github_plan" {
  name               = "cadence-github-plan"
  assume_role_policy = data.aws_iam_policy_document.github_trust["plan"].json
}

# No ReadOnlyAccess: the account is shared with Abundo, and a PR runs the workflow
# file from its own branch, so a branch can print anything this role can read. It
# gets only what `terraform plan -lock=false` needs to refresh infra/main.
resource "aws_iam_role_policy" "github_plan_read" {
  name = "cadence-github-plan-read"
  role = aws_iam_role.github_plan.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "ReadLambda"
        Effect   = "Allow"
        Action   = ["lambda:Get*", "lambda:List*"]
        Resource = local.cadence_lambda_arn
      },
      {
        Sid      = "ReadSchedule"
        Effect   = "Allow"
        Action   = ["scheduler:Get*", "scheduler:List*"]
        Resource = local.cadence_schedule_arn
      },
      {
        Sid      = "ReadRoles"
        Effect   = "Allow"
        Action   = ["iam:Get*", "iam:List*"]
        Resource = local.cadence_role_arn
      },
      {
        Sid      = "DescribeLogGroups"
        Effect   = "Allow"
        Action   = "logs:DescribeLogGroups"
        Resource = "*"
      },
      {
        Sid      = "ReadLogGroupTags"
        Effect   = "Allow"
        Action   = ["logs:ListTagsForResource", "logs:ListTagsLogGroup"]
        Resource = [local.cadence_log_group_arn, "${local.cadence_log_group_arn}:*"]
      },
      {
        Sid      = "ReadHttpApis"
        Effect   = "Allow"
        Action   = "apigateway:GET"
        Resource = ["arn:aws:apigateway:${local.region}::/apis", "arn:aws:apigateway:${local.region}::/apis/*"]
      },
      {
        # Tag-scoped: Abundo's pools and their client secrets stay unreadable.
        Sid    = "ReadCadenceUserPool"
        Effect = "Allow"
        Action = [
          "cognito-idp:DescribeUserPool",
          "cognito-idp:DescribeUserPoolClient",
          "cognito-idp:GetUserPoolMfaConfig",
          "cognito-idp:ListTagsForResource",
        ]
        Resource  = "arn:aws:cognito-idp:${local.region}:${local.account_id}:userpool/*"
        Condition = { StringEquals = { "aws:ResourceTag/project" = "cadence" } }
      },
      {
        Sid      = "ListStateBucket"
        Effect   = "Allow"
        Action   = "s3:ListBucket"
        Resource = aws_s3_bucket.state.arn
      },
      {
        Sid      = "ReadCurrentState"
        Effect   = "Allow"
        Action   = "s3:GetObject"
        Resource = "${aws_s3_bucket.state.arn}/${local.state_key}"
      },
      {
        Sid      = "ReadAlertTopic"
        Effect   = "Allow"
        Action   = ["sns:Get*", "sns:List*"]
        Resource = local.cadence_topic_arn
      },
      {
        Sid      = "ReadAlarm"
        Effect   = "Allow"
        Action   = ["cloudwatch:DescribeAlarms", "cloudwatch:ListTagsForResource"]
        Resource = local.cadence_alarm_arn
      },
      {
        Sid      = "ReadBudget"
        Effect   = "Allow"
        Action   = ["budgets:ViewBudget", "budgets:ListTagsForResource"]
        Resource = local.cadence_budget_arn
      },
    ]
  })
}

# Belt and braces: an explicit Deny wins over any Allow, so a later widening of the
# read policy still can't expose secret values, logs, table rows, old state
# versions or other buckets, and the preview can never write or delete state or lock.
resource "aws_iam_role_policy" "github_plan_deny_data_reads" {
  name = "cadence-github-plan-deny-data-reads"
  role = aws_iam_role.github_plan.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "DenySecretValues"
        Effect   = "Deny"
        Action   = ["secretsmanager:GetSecretValue", "secretsmanager:BatchGetSecretValue"]
        Resource = "*"
      },
      {
        Sid    = "DenyLogReads"
        Effect = "Deny"
        Action = [
          "logs:GetLogEvents",
          "logs:FilterLogEvents",
          "logs:StartQuery",
          "logs:GetQueryResults",
          "logs:StartLiveTail",
          "logs:GetLogRecord",
          "logs:Unmask",
        ]
        Resource = "*"
      },
      {
        Sid      = "DenyParameterReads"
        Effect   = "Deny"
        Action   = "ssm:GetParameter*"
        Resource = "*"
      },
      {
        Sid    = "DenyTableReads"
        Effect = "Deny"
        Action = [
          "dynamodb:GetItem",
          "dynamodb:BatchGetItem",
          "dynamodb:Query",
          "dynamodb:Scan",
          "dynamodb:PartiQLSelect",
        ]
        Resource = "*"
      },
      {
        Sid      = "DenyOldStateVersions"
        Effect   = "Deny"
        Action   = "s3:GetObjectVersion"
        Resource = "*"
      },
      {
        Sid         = "DenyOtherObjects"
        Effect      = "Deny"
        Action      = "s3:GetObject"
        NotResource = "${aws_s3_bucket.state.arn}/${local.state_key}"
      },
      {
        Sid      = "DenyObjectWrites"
        Effect   = "Deny"
        Action   = ["s3:PutObject", "s3:DeleteObject"]
        Resource = "*"
      },
      {
        Sid    = "DenyUserDirectoryReads"
        Effect = "Deny"
        Action = [
          "cognito-idp:ListUsers",
          "cognito-idp:ListUsersInGroup",
          "cognito-idp:AdminGetUser",
        ]
        Resource = "*"
      },
    ]
  })
}

# --- Release role: assumed only by a push to main ------------------------------------

# Trust is pinned to the main-branch push subject, so a PR or any other branch can
# never assume it. This, not the workflow's `if:`, is what keeps releases main-only.
resource "aws_iam_role" "github_apply" {
  name               = "cadence-github-apply"
  assume_role_policy = data.aws_iam_policy_document.github_trust["apply"].json
}

# Whole services on every resource, like Abundo's apply_scoped (decision B).
#
# In practice this role is admin of the whole AWS account. With iam:* it can attach
# AdministratorAccess to itself, so it can reach every bucket and secret. With s3:* it
# reads every bucket, including Abundo's Terraform state (its Google and Apple keys),
# and it is one step from Abundo's bank data. Anything that runs in the plan or apply
# jobs of a main-branch run holds it. Chosen for zero upkeep (decision B); the build
# job has no login for this reason.
#
# Its only SSM access is reading the two Turso parameters (/cadence/prod/TURSO_DATABASE_URL and
# /cadence/prod/TURSO_AUTH_TOKEN), so each release can apply database migrations before the new
# code goes live, plus the old /cadence/prod parameter until a later change deletes it.
# It may read no Secrets Manager value: Abundo shares the account.
resource "aws_iam_role_policy" "github_apply" {
  name = "cadence-github-apply"
  role = aws_iam_role.github_apply.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Sid    = "ManageCadenceServices"
        Effect = "Allow"
        Action = [
          "lambda:*",
          "iam:*",
          "scheduler:*",
          "logs:*",
          "s3:*",
          "tag:*",
          "sns:*",
          "cloudwatch:*",
          "budgets:*",
          "apigateway:*",
          "cognito-idp:*",
        ]
        Resource = "*"
      },
      {
        # The release's migration step reads the Turso keys from here.
        Sid      = "ReadTursoParameters"
        Effect   = "Allow"
        Action   = "ssm:GetParameters"
        Resource = local.cadence_turso_parameter_arns
      },
      {
        # The old all-in-one parameter: only a reverted release reads it. Removed with the parameter.
        Sid      = "ReadCadenceParameter"
        Effect   = "Allow"
        Action   = "ssm:GetParameter"
        Resource = local.cadence_prod_parameter_arn
      },
      {
        # Stops mistakes only: iam:* above can remove this Deny.
        Sid      = "DenySecretValues"
        Effect   = "Deny"
        Action   = ["secretsmanager:GetSecretValue", "secretsmanager:BatchGetSecretValue"]
        Resource = "*"
      },
      {
        # Stops mistakes only, like the statement above.
        Sid      = "DenySecretWrites"
        Effect   = "Deny"
        Action   = ["secretsmanager:PutSecretValue"]
        Resource = "*"
      },
    ]
  })
}
