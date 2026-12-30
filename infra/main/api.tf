# The app's server: a Cognito login, an HTTP API whose built-in JWT authorizer refuses
# anyone without a valid login, and a second Lambda (same zip as the nightly job) that
# serves every address. One `$default` route: adding an address needs no Terraform change.

locals {
  api_name = "cadence-api"
}

# --- Login: email + password; open sign-up, the emailed code proves the email ---

resource "aws_cognito_user_pool" "app" {
  name                     = "cadence"
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]
  mfa_configuration        = "OFF"
  deletion_protection      = "ACTIVE"

  # Anyone may sign up; the emailed code proves the email. The pre-sign-up trigger (sign_up.tf)
  # is a pass-through and runs for admin-create-user too. Every sign-up's code comes out of the
  # pool's COGNITO_DEFAULT daily email allowance (email_configuration below).
  admin_create_user_config {
    allow_admin_create_user_only = false
  }

  lambda_config {
    pre_sign_up = aws_lambda_function.sign_up.arn
  }

  password_policy {
    minimum_length = 10
  }

  verification_message_template {
    default_email_option = "CONFIRM_WITH_CODE"
    email_subject        = "Your Cadence code"
    email_message        = "Your Cadence code is {####}"
  }

  email_configuration {
    email_sending_account = "COGNITO_DEFAULT"
  }

  lifecycle {
    prevent_destroy = true
  }
}

# No client secret: a phone app can't keep one.
resource "aws_cognito_user_pool_client" "app" {
  name                          = "cadence-app"
  user_pool_id                  = aws_cognito_user_pool.app.id
  generate_secret               = false
  explicit_auth_flows           = ["ALLOW_USER_PASSWORD_AUTH", "ALLOW_REFRESH_TOKEN_AUTH"]
  prevent_user_existence_errors = "ENABLED"
}

# --- API Lambda: its own logs, read its own parameters ---

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${local.api_name}"
  retention_in_days = 30
}

resource "aws_iam_role" "api" {
  name               = local.api_name
  assume_role_policy = data.aws_iam_policy_document.lambda_assume.json
}

data "aws_iam_policy_document" "api" {
  statement {
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents"]
    resources = ["${aws_cloudwatch_log_group.api.arn}:*"]
  }

  statement {
    actions   = ["ssm:GetParameters"]
    resources = local.parameter_arns.api
  }

  # Start the plan build (plan_generation.tf) and nothing else.
  statement {
    actions   = ["lambda:InvokeFunction"]
    resources = [aws_lambda_function.plan_generation.arn]
  }
}

resource "aws_iam_role_policy" "api" {
  name   = local.api_name
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.api.json
}

resource "aws_lambda_function" "api" {
  function_name    = local.api_name
  role             = aws_iam_role.api.arn
  architectures    = ["arm64"]
  runtime          = "python3.12"
  handler          = "backend.handler.api_handler"
  timeout          = 29  # a few Turso calls, or one live COROS/Speediance login check (12 s) when she saves a login; the gateway stops at 30 s
  memory_size      = 512 # the coros-mcp import and speediance-cli during a login check
  filename         = local.lambda_zip
  source_code_hash = fileexists(local.lambda_zip) ? filebase64sha256(local.lambda_zip) : null

  environment {
    variables = {
      CADENCE_AWS_PARAMETER_PREFIX     = local.parameter_prefix
      CADENCE_AWS_PARAMETER_KEYS       = join(",", local.parameter_keys.api)
      CADENCE_PLAN_GENERATION_FUNCTION = aws_lambda_function.plan_generation.function_name
      PYTHON_KEYRING_BACKEND           = "keyring.backends.null.Keyring"
    }
  }

  depends_on = [aws_cloudwatch_log_group.api, aws_iam_role_policy.api]
}

# --- HTTP API with the JWT authorizer --------------------------------------------------

# No CORS: only the native app calls it.
resource "aws_apigatewayv2_api" "app" {
  name          = "cadence-app"
  protocol_type = "HTTP"
}

# The app sends the ID token: its `aud` is the client id and it carries the email.
resource "aws_apigatewayv2_authorizer" "cognito" {
  api_id           = aws_apigatewayv2_api.app.id
  name             = "cognito"
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]

  jwt_configuration {
    issuer   = "https://cognito-idp.ap-southeast-2.amazonaws.com/${aws_cognito_user_pool.app.id}"
    audience = [aws_cognito_user_pool_client.app.id]
  }
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.app.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "default" {
  api_id             = aws_apigatewayv2_api.app.id
  route_key          = "$default"
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type = "JWT"
  authorizer_id      = aws_apigatewayv2_authorizer.cognito.id
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.app.id
  name        = "$default"
  auto_deploy = true

  default_route_settings {
    throttling_burst_limit = 10
    throttling_rate_limit  = 5
  }
}

resource "aws_lambda_permission" "api" {
  statement_id  = "AllowApiGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.app.execution_arn}/*/*"
}
