# ---------------------------------------------------------------- private case data bucket
resource "aws_s3_bucket" "data" {
  bucket = local.data_bucket
  lifecycle { prevent_destroy = true }
}

resource "aws_s3_bucket_ownership_controls" "data" {
  bucket = aws_s3_bucket.data.id
  rule { object_ownership = "BucketOwnerEnforced" }
}

resource "aws_s3_bucket_public_access_block" "data" {
  bucket                  = aws_s3_bucket.data.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_versioning" "data" {
  # Evidence records the object version so a citation always opens the exact bytes that were analysed.
  bucket = aws_s3_bucket.data.id
  versioning_configuration { status = "Enabled" }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
    bucket_key_enabled = true
  }
}

resource "aws_s3_bucket_lifecycle_configuration" "data" {
  bucket = aws_s3_bucket.data.id
  rule {
    id     = "expire-case-objects"
    status = "Enabled"
    filter {}
    expiration { days = var.data_retention_days }
    noncurrent_version_expiration { noncurrent_days = 7 }
    abort_incomplete_multipart_upload { days_after_initiation = 1 }
  }
  rule {
    id     = "expired-delete-markers"
    status = "Enabled"
    filter {}
    expiration { expired_object_delete_marker = true }
  }
  depends_on = [aws_s3_bucket_versioning.data]
}

resource "aws_s3_bucket_cors_configuration" "data" {
  # Browser uploads (presigned POST) and source viewing (presigned GET, PDF.js range reads) from the app origin only.
  bucket = aws_s3_bucket.data.id
  cors_rule {
    allowed_origins = [local.web_origin]
    allowed_methods = ["GET", "HEAD", "POST"]
    allowed_headers = ["range", "content-type"]
    expose_headers  = ["Accept-Ranges", "Content-Range", "Content-Length", "ETag"]
    max_age_seconds = 600
  }
}

locals {
  data_bucket_policy = {
    Version = "2012-10-17"
    Statement = [
      merge(local.tls_only, { Resource = [aws_s3_bucket.data.arn, "${aws_s3_bucket.data.arn}/*"] }),
      {
        # Only the runtime roles can read case contents; deployment and administrator identities cannot.
        # (Administrators can still delete objects and versions for the documented teardown.)
        Sid       = "OnlyRuntimeRolesReadCaseObjects"
        Effect    = "Deny"
        Principal = "*"
        Action    = ["s3:GetObject", "s3:GetObjectVersion"]
        Resource  = "${aws_s3_bucket.data.arn}/*"
        Condition = { ArnNotEquals = { "aws:PrincipalArn" = [var.api_role_arn, var.worker_role_arn] } }
      },
      {
        Sid       = "EncryptedUploadsOnly"
        Effect    = "Deny"
        Principal = "*"
        Action    = "s3:PutObject"
        Resource  = "${aws_s3_bucket.data.arn}/*"
        Condition = { StringNotEquals = { "s3:x-amz-server-side-encryption" = "AES256" } }
      },
    ]
  }
}

resource "aws_s3_bucket_policy" "data" {
  bucket     = aws_s3_bucket.data.id
  policy     = jsonencode(local.data_bucket_policy)
  depends_on = [aws_s3_bucket_public_access_block.data]
}

# ---------------------------------------------------------------- single on-demand table
resource "aws_dynamodb_table" "main" {
  name                        = local.table_name
  billing_mode                = "PAY_PER_REQUEST"
  hash_key                    = "pk"
  range_key                   = "sk"
  deletion_protection_enabled = true

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "sk"
    type = "S"
  }
  point_in_time_recovery { enabled = var.point_in_time_recovery }
  server_side_encryption { enabled = false } # AWS-owned key encryption (always on, no KMS cost)

  lifecycle { prevent_destroy = true }
}
