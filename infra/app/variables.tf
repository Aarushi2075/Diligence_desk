variable "aws_account_id" {
  type = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "aws_account_id must be 12 digits."
  }
}

variable "region" {
  type    = string
  default = "ap-southeast-2"
  validation {
    condition     = var.region == "ap-southeast-2"
    error_message = "This project is restricted to ap-southeast-2."
  }
}

variable "name_prefix" {
  type    = string
  default = "diligence-desk"
}

variable "env" {
  type    = string
  default = "demo"
}

variable "api_role_arn" {
  description = "Runtime role created by infra/bootstrap."
  type        = string
}

variable "worker_role_arn" {
  description = "Runtime role created by infra/bootstrap."
  type        = string
}

variable "lambda_zip" {
  description = "Path to the Lambda bundle built by scripts/build_lambda.sh."
  type        = string
  default     = "../../build/lambda.zip"
}

variable "app_version" {
  description = "Git commit SHA being deployed (recorded in run provenance)."
  type        = string
  default     = "unversioned"
}

variable "worker_enabled" {
  description = <<-EOT
    Kill switch. false (default) sets DD_KILL_SWITCH=true: runs are refused with a visible blocked state and no
    paid inference happens. Set true only after the owner authorises live use.
  EOT
  type        = bool
  default     = false
}

variable "log_retention_days" {
  type    = number
  default = 14
}

variable "data_retention_days" {
  description = "Case objects (uploads, derived text, reports) expire after this many days."
  type        = number
  default     = 30
}

variable "point_in_time_recovery" {
  description = "DynamoDB PITR for the audit table (small cost)."
  type        = bool
  default     = true
}
