# The plan build the app starts (POST /plan/generate): Claude plus the COROS sync take minutes, past the
# HTTP API's 30-second limit, so the API Lambda starts this one asynchronously. Same zip, second handler.

locals {
  plan_generation_name = "cadence-plan-generation"
}

resource "aws_cloudwatch_log_group" "plan_generation" {
  name              = "/aws/lambda/${local.plan_generation_name}"
  retention_in_days = 30
}

# --- Role: its own logs, read the one secret (Turso, COROS and Claude are reached over HTTPS) ---

resource "aws_iam_role" "plan_generation" {
  name               = local.plan_generation_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "plan_generation" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.plan_generation.arn}:*"]
  }

  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.cadence.arn]
  }
}

resource "aws_iam_role_policy" "plan_generation" {
  name   = local.plan_generation_name
  role   = aws_iam_role.plan_generation.id
  policy = data.aws_iam_policy_document.plan_generation.json
}

# --- Lambda ----------------------------------------------------------------------------------

resource "aws_lambda_function" "plan_generation" {
  function_name    = local.plan_generation_name
  role             = aws_iam_role.plan_generation.arn
  architectures    = ["arm64"]
  runtime          = "python3.12"
  handler          = "backend.handler.plan_generation_handler"
  timeout          = 900 # Lambda max: a plan call and its retry share 540 s (a check-in's share 300 s), the COROS sync, then one strength call per focus (with its retry)
  memory_size      = 512
  filename         = local.lambda_zip
  source_code_hash = fileexists(local.lambda_zip) ? filebase64sha256(local.lambda_zip) : null

  environment {
    variables = {
      CADENCE_AWS_SECRET_ID  = aws_secretsmanager_secret.cadence.arn
      PYTHON_KEYRING_BACKEND = "keyring.backends.null.Keyring"
    }
  }

  depends_on = [aws_cloudwatch_log_group.plan_generation, aws_iam_role_policy.plan_generation]
}

# No retries: a retry would be a second paid Claude call. A late start must not make a paid call either
# (the app shows the build as failed after 16 minutes), so a start not delivered within a minute is dropped.
resource "aws_lambda_function_event_invoke_config" "plan_generation" {
  function_name                = aws_lambda_function.plan_generation.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 60
}
