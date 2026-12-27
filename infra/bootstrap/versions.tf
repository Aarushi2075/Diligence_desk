terraform {
  # S3 native state locking (use_lockfile) needs >= 1.11. CI pins an exact version.
  required_version = ">= 1.11.0, < 2.0.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = ">= 6.0.0, < 7.0.0"
    }
  }
  # First apply uses local state. Then migrate to the bucket this root creates, under its own key:
  #   terraform init -migrate-state -backend-config=backend.hcl
  # backend "s3" {}
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.aws_account_id]
  default_tags {
    tags = { Project = var.name_prefix, ManagedBy = "terraform", Root = "bootstrap" }
  }
}
