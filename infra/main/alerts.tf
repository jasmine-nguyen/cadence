# Failure alerting: one email per 5-minute window with a failed nightly run (the logs name each person by short id), at most about one a day for the daily reminder, plus a monthly cost budget.

# No kms_master_key_id: the AWS-managed SNS key blocks CloudWatch alarms from publishing.
resource "aws_sns_topic" "nightly_alerts" {
  name = "${local.name}-alerts"
}

# AWS emails a confirmation link; nothing is delivered until it's clicked.
resource "aws_sns_topic_subscription" "nightly_alerts_email" {
  topic_arn = aws_sns_topic.nightly_alerts.arn
  protocol  = "email"
  endpoint  = var.alert_email
}

# Retries are off, so a failed night is one Errors datapoint (timeouts count too). The nightly
# alarm's short period puts it back to OK minutes later, so each failed night sends a fresh email.
# No ok_actions: an "OK" email would read as "fixed".
# By choice there's no "didn't run at all" alarm: a night the schedule never fires is silent.
# Every 15-minute reminder tick reads the secret and Turso before checking if it's due, so a
# broken database fails every tick. Its one-day period keeps the alarm in ALARM through an
# outage (one email); it returns to OK only after a full day without errors.
resource "aws_cloudwatch_metric_alarm" "errors" {
  for_each = {
    (local.name)                 = { description = "The 22:00 nightly run failed", period = 300, logs_since = "1h" }
    (local.nightly_starter_name) = { description = "The 22:00 nightly starter failed", period = 300, logs_since = "1h" }
    (local.reminder_name)        = { description = "The daily reminder failed to send", period = 86400, logs_since = "24h" }
  }
  alarm_name          = "${each.key}-errors"
  alarm_description   = "${each.value.description}. Check: aws logs tail /aws/lambda/${each.key} --region ap-southeast-2 --since ${each.value.logs_since}"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = each.key }
  statistic           = "Sum"
  period              = each.value.period
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.nightly_alerts.arn]
  depends_on          = [aws_lambda_function.nightly, aws_lambda_function.nightly_starter, aws_lambda_function.reminder]
}

moved {
  from = aws_cloudwatch_metric_alarm.nightly_errors
  to   = aws_cloudwatch_metric_alarm.errors["cadence-nightly"]
}

# Counts only costs tagged project = cadence (the account is shared with Abundo). Relies on the
# `project` cost allocation tag being Active in Billing (switched on once; check with
# `aws ce list-cost-allocation-tags --tag-keys project`); if it's ever inactive this matches
# nothing and never emails. Emails directly, not through SNS, so the topic needs no policy for
# budgets.amazonaws.com. Expected spend is about US$0.50/month.
resource "aws_budgets_budget" "monthly_cost" {
  name         = "cadence-monthly-cost"
  budget_type  = "COST"
  limit_amount = "5"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  cost_filter {
    name   = "TagKeyValue"
    values = ["user:project$cadence"]
  }

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }
}
