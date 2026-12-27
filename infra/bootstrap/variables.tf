variable "aws_account_id" {
  description = "The one AWS account this project may touch (12 digits)."
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
    error_message = "aws_account_id must be 12 digits."
  }
}

variable "region" {
  description = "All case data, auth, inference and logs stay here."
  type        = string
  default     = "ap-southeast-2"
  validation {
    condition     = var.region == "ap-southeast-2"
    error_message = "This project is restricted to ap-southeast-2."
  }
}

variable "name_prefix" {
  description = "Prefix for every named resource; deploy permissions are scoped to it."
  type        = string
  default     = "diligence-desk"
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,20}$", var.name_prefix))
    error_message = "Lowercase letters, digits and hyphens, 3-21 characters."
  }
}

variable "env" {
  description = "Single demo environment name."
  type        = string
  default     = "demo"
}

variable "github_owner" {
  description = "GitHub organisation or user that owns the repository (exact, case-sensitive as GitHub reports it)."
  type        = string
}

variable "github_repo" {
  description = "Repository name."
  type        = string
}

variable "github_subject" {
  description = <<-EOT
    Exact OIDC subject the deploy role trusts. Leave empty for the traditional branch form
    repo:OWNER/REPO:ref:refs/heads/main. If the repository uses immutable subject IDs, set the exact
    documented value (it must still pin the main branch). Wildcards are rejected.
  EOT
  type        = string
  default     = ""
  validation {
    condition     = !can(regex("[*?]", var.github_subject))
    error_message = "Wildcards are not allowed in the OIDC subject."
  }
}

variable "create_oidc_provider" {
  description = "Create the account's GitHub OIDC provider. Set false (and import it) if the account already has one."
  type        = bool
  default     = true
}

variable "state_bucket_name" {
  description = "Globally unique name for the encrypted Terraform state bucket."
  type        = string
}

variable "model_id" {
  description = "The single Bedrock foundation model the worker may invoke (direct regional ID, no inference profile)."
  type        = string
  default     = "amazon.nova-lite-v1:0"
  validation {
    condition     = !can(regex("^(apac|au|us|eu|global)\\.", var.model_id)) && !can(regex("[*?]", var.model_id))
    error_message = "Use a direct regional model ID; inference profiles and wildcards are not allowed."
  }
}
