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
