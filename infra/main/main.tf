# The nightly job: a Lambda run at 22:00 Australia/Melbourne by EventBridge Scheduler.
# No VPC: the job only needs the public internet, and a NAT gateway would cost ~US$45/month.

locals {
  name       = "cadence-nightly"
  lambda_zip = "${path.module}/../../backend/build/cadence-lambda.zip"
}

data "aws_caller_identity" "current" {}

# Each key is its own SSM SecureString, /cadence/prod/<KEY> (standard tier, default aws/ssm key).
# Jas creates them by hand via CLI; they are never Terraform resources or data sources, so
# their values stay out of state and plans work with the preview role's ssm:GetParameter* deny.
# Each Lambda may read only the keys listed for it here, in one GetParameters call
# (backend/secrets.py reads CADENCE_AWS_PARAMETER_PREFIX + each of CADENCE_AWS_PARAMETER_KEYS).
# At most 10 keys a Lambda: the most one call takes.
locals {
  parameter_prefix = "/cadence/prod/"
  parameter_keys = {
    nightly         = ["TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "CLAUDE_API_KEY", "CADENCE_CREDS_KEY", "CADENCE_INVITED_EMAILS"]
    nightly_starter = ["TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN"]
    plan_generation = ["TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "CLAUDE_API_KEY", "CADENCE_CREDS_KEY"]
    api             = ["TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "CADENCE_CREDS_KEY", "CADENCE_INVITED_EMAILS"]
    reminder        = ["TURSO_DATABASE_URL", "TURSO_AUTH_TOKEN", "EXPO_ACCESS_TOKEN"]
  }
  parameter_arns = {
    for fn, keys in local.parameter_keys : fn => [
      for k in keys : "arn:aws:ssm:ap-southeast-2:${data.aws_caller_identity.current.account_id}:parameter${local.parameter_prefix}${k}"
    ]
  }
}

resource "aws_cloudwatch_log_group" "nightly" {
  name              = "/aws/lambda/${local.name}"
  retention_in_days = 30
}

# --- Lambda execution role: write its own logs, read its own parameters ---

data "aws_iam_policy_document" "lambda_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "nightly" {
  name               = local.name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "nightly" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.nightly.arn}:*"]
  }

  statement {
    actions   = ["ssm:GetParameters"]
    resources = local.parameter_arns.nightly
  }

  # A failed night emails why (backend/nightly_failure_reasons.py) through the alarm's topic.
  statement {
    actions   = ["sns:Publish"]
    resources = [aws_sns_topic.nightly_alerts.arn]
  }
}

resource "aws_iam_role_policy" "nightly" {
  name   = local.name
  role   = aws_iam_role.nightly.id
  policy = data.aws_iam_policy_document.nightly.json
}

# --- Lambda --------------------------------------------------------------------

resource "aws_lambda_function" "nightly" {
  function_name = local.name
  role          = aws_iam_role.nightly.arn
  architectures = ["arm64"]
  runtime       = "python3.12"
  handler       = "backend.handler.handler"
  timeout       = 900 # Lambda max: COROS reads, the coach call and its retry (sharing 300 s), the sync and the GM2 push
  memory_size   = 512
  filename      = local.lambda_zip
  # Guarded so CI's `terraform validate` passes without the gitignored zip.
  source_code_hash = fileexists(local.lambda_zip) ? filebase64sha256(local.lambda_zip) : null

  environment {
    variables = {
      CADENCE_AWS_PARAMETER_PREFIX = local.parameter_prefix
      CADENCE_AWS_PARAMETER_KEYS   = join(",", local.parameter_keys.nightly)
      CADENCE_SNS_ALERT_TOPIC_ARN  = aws_sns_topic.nightly_alerts.arn
      PYTHON_KEYRING_BACKEND       = "keyring.backends.null.Keyring"
      # Only /tmp is writable: without this, speediance-cli falls back to the read-only
      # package folder. Expect a fresh Speediance login after cold starts.
      SPEEDIANCE_TOKEN_CACHE = "/tmp/speediance/token.json"
    }
  }

  depends_on = [aws_cloudwatch_log_group.nightly, aws_iam_role_policy.nightly]
}

# No retries: a retried run could write duplicate COROS workouts. A failed night is
# skipped, the next night catches up, and Jas can invoke it by hand. Scheduler invokes
# Lambda asynchronously, and Lambda's own async retry default is 2, so turn it off here too.
resource "aws_lambda_function_event_invoke_config" "nightly" {
  function_name                = aws_lambda_function.nightly.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 3600
}

# --- Scheduler: 22:00 Melbourne, daylight saving handled by the time zone -------

data "aws_iam_policy_document" "scheduler_assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  name               = "${local.name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_assume.json
}

data "aws_iam_policy_document" "scheduler" {
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.nightly_starter.arn, aws_lambda_function.reminder.arn]
  }
}

resource "aws_iam_role_policy" "scheduler" {
  name   = "${local.name}-scheduler"
  role   = aws_iam_role.scheduler.id
  policy = data.aws_iam_policy_document.scheduler.json
}

resource "aws_scheduler_schedule" "nightly" {
  name                         = local.name
  schedule_expression          = "cron(0 22 * * ? *)"
  schedule_expression_timezone = "Australia/Melbourne"

  flexible_time_window {
    mode = "OFF"
  }

  # The starter (nightly_starter.tf) starts one nightly run per person.
  target {
    arn      = aws_lambda_function.nightly_starter.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ source = "schedule" })

    # No retries: a retried start could run someone's night twice and write duplicate COROS workouts.
    retry_policy {
      maximum_retry_attempts       = 0
      maximum_event_age_in_seconds = 3600
    }
  }
}

# The daytime results check: the same starter and nightly Lambda, told to only mark finished runs done. Ends at 21:00,
# as 22:00 is the nightly check's (backend/plan_pause.py, NIGHTLY_CHECK_HOUR).
resource "aws_scheduler_schedule" "results_check" {
  name                         = "cadence-results-check"
  schedule_expression          = "cron(0 6-21 * * ? *)"
  schedule_expression_timezone = "Australia/Melbourne"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.nightly_starter.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ source = "schedule", results_only = true })

    # No retries: the next hour tries again.
    retry_policy {
      maximum_retry_attempts       = 0
      maximum_event_age_in_seconds = 300
    }
  }
}
