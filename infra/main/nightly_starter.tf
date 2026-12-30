# The 22:00 schedule's target (backend.handler.nightly_starter_handler): starts one cadence-nightly run per person
# (async, event {source, user_id}), so each night gets its own 15 minutes and fails alone. Same zip, its own handler.

locals {
  nightly_starter_name = "cadence-nightly-starter"
}

resource "aws_cloudwatch_log_group" "nightly_starter" {
  name              = "/aws/lambda/${local.nightly_starter_name}"
  retention_in_days = 30
}

# --- Role: its own logs, read its own parameters (Turso is reached over HTTPS), start the nightly Lambda ---

resource "aws_iam_role" "nightly_starter" {
  name               = local.nightly_starter_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "nightly_starter" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.nightly_starter.arn}:*"]
  }

  statement {
    actions   = ["ssm:GetParameters"]
    resources = local.parameter_arns.nightly_starter
  }

  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.nightly.arn]
  }
}

resource "aws_iam_role_policy" "nightly_starter" {
  name   = local.nightly_starter_name
  role   = aws_iam_role.nightly_starter.id
  policy = data.aws_iam_policy_document.nightly_starter.json
}

# --- Lambda ----------------------------------------------------------------------------------

resource "aws_lambda_function" "nightly_starter" {
  function_name    = local.nightly_starter_name
  role             = aws_iam_role.nightly_starter.arn
  architectures    = ["arm64"]
  runtime          = "python3.12"
  handler          = "backend.handler.nightly_starter_handler"
  timeout          = 60 # one Turso read and one async invoke per person
  memory_size      = 256
  filename         = local.lambda_zip
  source_code_hash = fileexists(local.lambda_zip) ? filebase64sha256(local.lambda_zip) : null

  environment {
    variables = {
      CADENCE_AWS_PARAMETER_PREFIX = local.parameter_prefix
      CADENCE_AWS_PARAMETER_KEYS   = join(",", local.parameter_keys.nightly_starter)
      CADENCE_NIGHTLY_FUNCTION     = aws_lambda_function.nightly.function_name
    }
  }

  depends_on = [aws_cloudwatch_log_group.nightly_starter, aws_iam_role_policy.nightly_starter]
}

# No retries: a retried starter would start a second night for everyone it already started.
resource "aws_lambda_function_event_invoke_config" "nightly_starter" {
  function_name                = aws_lambda_function.nightly_starter.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 3600
}
