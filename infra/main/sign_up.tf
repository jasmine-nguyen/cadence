# The login's pre-sign-up trigger (backend.handler.pre_sign_up_handler): refuses any email not in the secret's
# CADENCE_INVITED_EMAILS before Cognito sends a code. Same zip, its own handler. Logs the outcome only.

locals {
  sign_up_name = "cadence-sign-up"
}

resource "aws_cloudwatch_log_group" "sign_up" {
  name              = "/aws/lambda/${local.sign_up_name}"
  retention_in_days = 30
}

# --- Role: its own logs, read the one secret --------------------------------------------------

resource "aws_iam_role" "sign_up" {
  name               = local.sign_up_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "sign_up" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.sign_up.arn}:*"]
  }

  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.cadence.arn]
  }
}

resource "aws_iam_role_policy" "sign_up" {
  name   = local.sign_up_name
  role   = aws_iam_role.sign_up.id
  policy = data.aws_iam_policy_document.sign_up.json
}

# --- Lambda ----------------------------------------------------------------------------------

resource "aws_lambda_function" "sign_up" {
  function_name    = local.sign_up_name
  role             = aws_iam_role.sign_up.arn
  architectures    = ["arm64"]
  runtime          = "python3.12"
  handler          = "backend.handler.pre_sign_up_handler"
  timeout          = 5 # Cognito waits 5 s for a trigger
  memory_size      = 256
  filename         = local.lambda_zip
  source_code_hash = fileexists(local.lambda_zip) ? filebase64sha256(local.lambda_zip) : null

  environment {
    variables = {
      CADENCE_AWS_SECRET_ID  = aws_secretsmanager_secret.cadence.arn
      PYTHON_KEYRING_BACKEND = "keyring.backends.null.Keyring"
    }
  }

  depends_on = [aws_cloudwatch_log_group.sign_up, aws_iam_role_policy.sign_up]
}

resource "aws_lambda_permission" "sign_up" {
  statement_id  = "AllowCognitoPreSignUp"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.sign_up.function_name
  principal     = "cognito-idp.amazonaws.com"
  source_arn    = aws_cognito_user_pool.app.arn
}
