variable "alert_email" {
  type        = string
  description = "Where nightly-failure and budget emails go. Set in terraform.tfvars (gitignored) or TF_VAR_alert_email; never committed."

  validation {
    condition     = can(regex("@", var.alert_email))
    error_message = "alert_email must be an email address."
  }
}
