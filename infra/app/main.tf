locals {
  p             = "${var.name_prefix}-${var.env}"
  acct          = var.aws_account_id
  region        = var.region
  table_name    = "${var.name_prefix}-${var.env}"
  data_bucket   = "${var.name_prefix}-data-${local.acct}-${var.env}"
  web_bucket    = "${var.name_prefix}-web-${local.acct}-${var.env}"
  api_function  = "${local.p}-api"
  work_function = "${local.p}-worker"
  web_origin    = "https://${aws_cloudfront_distribution.web.domain_name}"
  api_scope     = "${aws_cognito_resource_server.api.identifier}/access"
  cognito_url   = "https://${aws_cognito_user_pool_domain.main.domain}.auth.${local.region}.amazoncognito.com"
  issuer        = "https://cognito-idp.${local.region}.amazonaws.com/${aws_cognito_user_pool.main.id}"
  tls_only = {
    Sid       = "DenyInsecureTransport"
    Effect    = "Deny"
    Principal = "*"
    Action    = "s3:*"
    Condition = { Bool = { "aws:SecureTransport" = "false" } }
  }
}

resource "random_id" "log_salt" {
  # Salt for pseudonymous owner references in logs. Not a credential.
  byte_length = 16
}
