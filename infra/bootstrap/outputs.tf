output "state_bucket_name" {
  description = "S3 bucket holding Terraform state. Must match the backend bucket in infra/main/versions.tf."
  value       = aws_s3_bucket.state.id
}

output "region" {
  description = "Region the state bucket lives in."
  value       = "ap-southeast-2"
}

output "github_plan_role_arn" {
  description = "Role PR runs assume for the AWS preview. Set as the AWS_PLAN_ROLE_ARN repository variable."
  value       = aws_iam_role.github_plan.arn
}

output "github_apply_role_arn" {
  description = "Role pushes to main assume to release. Set as the AWS_APPLY_ROLE_ARN repository variable."
  value       = aws_iam_role.github_apply.arn
}
