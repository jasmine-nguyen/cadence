# The daily reminder (backend/daily_reminder.py): every 15 minutes, send Jas's push through Expo's push service
# when her reminder time falls in that quarter hour on a day with a planned run. Same zip, its own handler.

locals {
  reminder_name = "cadence-reminder"
}

resource "aws_cloudwatch_log_group" "reminder" {
  name              = "/aws/lambda/${local.reminder_name}"
  retention_in_days = 30
}

# --- Role: its own logs, read its own parameters (Turso and Expo are reached over HTTPS) ---

resource "aws_iam_role" "reminder" {
  name               = local.reminder_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "reminder" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.reminder.arn}:*"]
  }

  statement {
    actions   = ["ssm:GetParameters"]
    resources = local.parameter_arns.reminder
  }
}

resource "aws_iam_role_policy" "reminder" {
  name   = local.reminder_name
  role   = aws_iam_role.reminder.id
  policy = data.aws_iam_policy_document.reminder.json
}

# --- Lambda ----------------------------------------------------------------------------------

resource "aws_lambda_function" "reminder" {
  function_name    = local.reminder_name
  role             = aws_iam_role.reminder.arn
  architectures    = ["arm64"]
  runtime          = "python3.12"
  handler          = "backend.handler.reminder_handler"
  timeout          = 30 # a few Turso reads and one Expo POST
  memory_size      = 256
  filename         = local.lambda_zip
  source_code_hash = fileexists(local.lambda_zip) ? filebase64sha256(local.lambda_zip) : null

  environment {
    variables = {
      CADENCE_AWS_PARAMETER_PREFIX = local.parameter_prefix
      CADENCE_AWS_PARAMETER_KEYS   = join(",", local.parameter_keys.reminder)
      PYTHON_KEYRING_BACKEND       = "keyring.backends.null.Keyring"
    }
  }

  depends_on = [aws_cloudwatch_log_group.reminder, aws_iam_role_policy.reminder]
}

# No retries: the next tick runs in 15 minutes, and a reminder is claimed before it's sent anyway.
resource "aws_lambda_function_event_invoke_config" "reminder" {
  function_name                = aws_lambda_function.reminder.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 300
}

resource "aws_scheduler_schedule" "reminder" {
  name                         = local.reminder_name
  schedule_expression          = "cron(0/15 * * * ? *)"
  schedule_expression_timezone = "Australia/Melbourne"

  flexible_time_window {
    mode = "OFF"
  }

  target {
    arn      = aws_lambda_function.reminder.arn
    role_arn = aws_iam_role.scheduler.arn
    input    = jsonencode({ source = "schedule" })

    retry_policy {
      maximum_retry_attempts       = 0
      maximum_event_age_in_seconds = 300
    }
  }
}
