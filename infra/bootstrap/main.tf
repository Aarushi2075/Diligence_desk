locals {
  p          = var.name_prefix
  acct       = var.aws_account_id
  region     = var.region
  oidc_host  = "token.actions.githubusercontent.com"
  subject    = var.github_subject != "" ? var.github_subject : "repo:${var.github_owner}/${var.github_repo}:ref:refs/heads/main"
  oidc_arn   = var.create_oidc_provider ? aws_iam_openid_connect_provider.github[0].arn : "arn:aws:iam::${local.acct}:oidc-provider/${local.oidc_host}"
  state_arn  = "arn:aws:s3:::${var.state_bucket_name}"
  app_key    = "app/terraform.tfstate"
  table_name = "${local.p}-${var.env}"
  # Names the app root must use; runtime policies are written against them before the resources exist.
  data_bucket   = "${local.p}-data-${local.acct}-${var.env}"
  web_bucket    = "${local.p}-web-${local.acct}-${var.env}"
  api_function  = "${local.p}-${var.env}-api"
  work_function = "${local.p}-${var.env}-worker"
  fn_arn        = "arn:aws:lambda:${local.region}:${local.acct}:function"
  log_arn       = "arn:aws:logs:${local.region}:${local.acct}:log-group"
  table_arn     = "arn:aws:dynamodb:${local.region}:${local.acct}:table/${local.table_name}"
  model_arn     = "arn:aws:bedrock:${local.region}::foundation-model/${var.model_id}"
}

# ---------------------------------------------------------------- state bucket (S3 native locking)
resource "aws_s3_bucket" "state" {
  bucket = var.state_bucket_name
  lifecycle { prevent_destroy = true }
}

resource "aws_s3_bucket_ownership_controls" "state" {
  bucket = aws_s3_bucket.state.id
  rule { object_ownership = "BucketOwnerEnforced" }
}

resource "aws_s3_bucket_public_access_block" "state" {
  bucket                  = aws_s3_bucket.state.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "state" {
  bucket = aws_s3_bucket.state.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "state" {
  bucket = aws_s3_bucket.state.id
  rule {
    id     = "old-state-versions"
    status = "Enabled"
    filter {}
    noncurrent_version_expiration {
      noncurrent_days           = 90
      newer_noncurrent_versions = 20
    }
    abort_incomplete_multipart_upload { days_after_initiation = 1 }
  }
}

locals {
  state_bucket_policy = {
    Version = "2012-10-17"
    Statement = [
      {
        Sid       = "DenyInsecureTransport"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:*"
        Resource  = [local.state_arn, "${local.state_arn}/*"]
        Condition = { Bool = { "aws:SecureTransport" = "false" } }
      },
      {
        # The deploy role must never read bootstrap state.
        Sid       = "DenyDeployRoleBootstrapState"
        Effect    = "Deny"
        Principal = { AWS = aws_iam_role.deploy.arn }
        Action    = "s3:*"
        Resource  = "${local.state_arn}/bootstrap/*"
      },
    ]
  }
}

resource "aws_s3_bucket_policy" "state" {
  bucket     = aws_s3_bucket.state.id
  policy     = jsonencode(local.state_bucket_policy)
  depends_on = [aws_s3_bucket_public_access_block.state]
}

# ---------------------------------------------------------------- GitHub OIDC provider
resource "aws_iam_openid_connect_provider" "github" {
  count          = var.create_oidc_provider ? 1 : 0
  url            = "https://${local.oidc_host}"
  client_id_list = ["sts.amazonaws.com"]
}
