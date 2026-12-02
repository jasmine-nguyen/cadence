# Failure alerting: one email per failed nightly run or daily reminder, plus a monthly cost budget.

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

# Retries are off, so a failed night is one Errors datapoint (timeouts count too). The short
# period puts the alarm back to OK minutes later, so each failed night sends a fresh email.
# No ok_actions: an "OK" email would read as "fixed".
# By choice there's no "didn't run at all" alarm: a night the schedule never fires is silent.
# The reminder only fails on the tick it's due (once a day), so it emails at most once a day too.
resource "aws_cloudwatch_metric_alarm" "errors" {
  for_each = {
    (local.name)          = "The 22:00 nightly run failed"
    (local.reminder_name) = "The daily reminder failed to send"
  }
  alarm_name          = "${each.key}-errors"
  alarm_description   = "${each.value}. Check: aws logs tail /aws/lambda/${each.key} --since 1h"
  namespace           = "AWS/Lambda"
  metric_name         = "Errors"
  dimensions          = { FunctionName = each.key }
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.nightly_alerts.arn]
  depends_on          = [aws_lambda_function.nightly, aws_lambda_function.reminder]
}

moved {
  from = aws_cloudwatch_metric_alarm.nightly_errors
  to   = aws_cloudwatch_metric_alarm.errors["cadence-nightly"]
}

# Covers the whole account (today that's Cadence). Emails directly, not through SNS, so the
# topic needs no policy for budgets.amazonaws.com. Expected spend is about US$0.40/month.
resource "aws_budgets_budget" "monthly_cost" {
  name         = "cadence-monthly-cost"
  budget_type  = "COST"
  limit_amount = "5"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
  }
}
