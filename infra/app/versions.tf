terraform {
  required_version = ">= 1.11.0, < 2.0.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.0.0, < 7.0.0"
    }
    random = {
      source  = "hashicorp/random"
      version = ">= 3.6.0, < 4.0.0"
    }
  }
  # Partial config; values come from backend.hcl (gitignored), produced by the bootstrap output app_backend_hcl.
  # S3 native locking: use_lockfile = true. No DynamoDB lock table.
  backend "s3" {}
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.aws_account_id]
  default_tags {
    tags = { Project = var.name_prefix, Env = var.env, ManagedBy = "terraform", Root = "app" }
  }
}
