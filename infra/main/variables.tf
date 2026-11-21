variable "alert_email" {
  type        = string
  description = "Where nightly-failure and budget emails go. GitHub passes the CADENCE_ALERT_EMAIL secret; by hand, terraform.tfvars (gitignored) or TF_VAR_alert_email. Never committed."
  sensitive   = true

  validation {
    condition     = can(regex("@", var.alert_email))
    error_message = "alert_email must be an email address."
  }
}
