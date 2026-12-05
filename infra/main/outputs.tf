output "function_name" {
  value = aws_lambda_function.nightly.function_name
}

output "secret_arn" {
  value = aws_secretsmanager_secret.cadence.arn
}

output "schedule_name" {
  value = aws_scheduler_schedule.nightly.name
}

output "log_group_name" {
  value = aws_cloudwatch_log_group.nightly.name
}

output "alerts_topic_arn" {
  value = aws_sns_topic.nightly_alerts.arn
}

# None of these is secret; the app's config needs them (CAD-11).
output "api_url" {
  value = aws_apigatewayv2_stage.default.invoke_url
}

output "user_pool_id" {
  value = aws_cognito_user_pool.app.id
}

output "user_pool_client_id" {
  value = aws_cognito_user_pool_client.app.id
}

output "nightly_starter_function_name" {
  value = aws_lambda_function.nightly_starter.function_name
}

output "reminder_function_name" {
  value = aws_lambda_function.reminder.function_name
}
