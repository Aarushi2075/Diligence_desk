# ---------------------------------------------------------------- Cognito accounts
# Anyone with the link can create an account with their email address. Cognito's own pages handle sign-up, sign-in and
# forgotten passwords. Its built-in email sender allows about 50 messages a day for the whole AWS account.
resource "aws_cognito_user_pool" "main" {
  name                     = local.p
  deletion_protection      = "ACTIVE"
  mfa_configuration        = "OPTIONAL"
  username_attributes      = ["email"]
  auto_verified_attributes = ["email"]

  admin_create_user_config {
    allow_admin_create_user_only = false
  }
  software_token_mfa_configuration { enabled = true }
  password_policy {
    minimum_length                   = 8 # length only
    require_lowercase                = false
    require_uppercase                = false
    require_numbers                  = false
    require_symbols                  = false
    temporary_password_validity_days = 3
  }
  account_recovery_setting {
    recovery_mechanism {
      name     = "verified_email"
      priority = 1
    }
  }
  lifecycle { prevent_destroy = true }
}

resource "aws_cognito_resource_server" "api" {
  user_pool_id = aws_cognito_user_pool.main.id
  identifier   = "diligence-api"
  name         = "Diligence Desk API"
  scope {
    scope_name        = "access"
    scope_description = "Use the Diligence Desk API"
  }
}

resource "aws_cognito_user_pool_client" "web" {
  name                                 = "${local.p}-web"
  user_pool_id                         = aws_cognito_user_pool.main.id
  generate_secret                      = false # public SPA client
  allowed_oauth_flows_user_pool_client = true
  allowed_oauth_flows                  = ["code"]
  allowed_oauth_scopes                 = ["openid", "email", local.api_scope]
  supported_identity_providers         = ["COGNITO"]
  callback_urls                        = ["${local.web_origin}/"]
  logout_urls                          = ["${local.web_origin}/"]
  explicit_auth_flows                  = ["ALLOW_REFRESH_TOKEN_AUTH", "ALLOW_USER_SRP_AUTH"]
  prevent_user_existence_errors        = "ENABLED"
  enable_token_revocation              = true
  access_token_validity                = 60
  id_token_validity                    = 60
  refresh_token_validity               = 12
  token_validity_units {
    access_token  = "minutes"
    id_token      = "minutes"
    refresh_token = "hours"
  }
}

resource "aws_cognito_user_pool_domain" "main" {
  domain                = "${local.p}-${local.acct}"
  user_pool_id          = aws_cognito_user_pool.main.id
  managed_login_version = 2
}

resource "aws_cognito_managed_login_branding" "web" {
  user_pool_id                = aws_cognito_user_pool.main.id
  client_id                   = aws_cognito_user_pool_client.web.id
  use_cognito_provided_values = true
}
