# Offline assertions for the deployable environment (mock providers: no AWS calls, no credentials).
mock_provider "aws" {
  mock_resource "aws_cloudwatch_log_group" {
    defaults = { arn = "arn:aws:logs:ap-southeast-2:123456789012:log-group:/mock" }
  }
  mock_resource "aws_apigatewayv2_api" {
    defaults = {
      execution_arn = "arn:aws:execute-api:ap-southeast-2:123456789012:abc123"
      api_endpoint  = "https://abc123.execute-api.ap-southeast-2.amazonaws.com"
    }
  }
  mock_resource "aws_cloudfront_distribution" {
    defaults = {
      arn         = "arn:aws:cloudfront::123456789012:distribution/EMOCK"
      domain_name = "dmock.cloudfront.net"
    }
  }
  mock_resource "aws_s3_bucket" {
    defaults = { arn = "arn:aws:s3:::mock-bucket" }
  }
  mock_resource "aws_lambda_function" {
    defaults = {
      arn        = "arn:aws:lambda:ap-southeast-2:123456789012:function:mock"
      invoke_arn = "arn:aws:apigateway:ap-southeast-2:lambda:path/2015-03-31/functions/arn:aws:lambda:ap-southeast-2:123456789012:function:mock/invocations"
    }
  }
}
mock_provider "random" {
  mock_resource "random_password" {
    defaults = { result = "mock-session-key-mock-session-key-mock-session-key" }
  }
}

variables {
  aws_account_id  = "123456789012"
  api_role_arn    = "arn:aws:iam::123456789012:role/diligence-desk-demo-api-role"
  worker_role_arn = "arn:aws:iam::123456789012:role/diligence-desk-demo-worker-role"
  lambda_zip      = "tests/fixtures/dummy.zip"
}

run "data_bucket_is_private_encrypted_and_runtime_only" {
  command = apply
  assert {
    condition = alltrue([
      aws_s3_bucket_public_access_block.data.block_public_acls,
      aws_s3_bucket_public_access_block.data.block_public_policy,
      aws_s3_bucket_public_access_block.data.ignore_public_acls,
      aws_s3_bucket_public_access_block.data.restrict_public_buckets,
    ])
    error_message = "Data bucket must block all public access."
  }
  assert {
    condition     = one(one(aws_s3_bucket_server_side_encryption_configuration.data.rule).apply_server_side_encryption_by_default).sse_algorithm == "AES256"
    error_message = "Data bucket must be encrypted."
  }
  assert {
    condition     = aws_s3_bucket_versioning.data.versioning_configuration[0].status == "Enabled"
    error_message = "Data bucket must be versioned (evidence pins object versions)."
  }
  assert {
    condition     = local.data_bucket_policy.Statement[0].Condition.Bool["aws:SecureTransport"] == "false"
    error_message = "Data bucket must deny non-TLS access."
  }
  assert {
    condition = (
      local.data_bucket_policy.Statement[1].Effect == "Deny" &&
      toset(local.data_bucket_policy.Statement[1].Condition.ArnNotEquals["aws:PrincipalArn"]) == toset([var.api_role_arn, var.worker_role_arn])
    )
    error_message = "Only runtime roles may read case objects."
  }
  assert {
    condition     = one(one(aws_s3_bucket_cors_configuration.data.cors_rule).allowed_origins) == local.web_origin
    error_message = "Data bucket CORS must allow only the app origin."
  }
  assert {
    condition     = !contains(tolist(one(aws_s3_bucket_cors_configuration.data.cors_rule).allowed_origins), "*")
    error_message = "No wildcard CORS origin."
  }
}

run "static_site_is_private_behind_oac" {
  command = apply
  assert {
    condition     = aws_s3_bucket_public_access_block.web.restrict_public_buckets && aws_s3_bucket_public_access_block.web.block_public_policy
    error_message = "Web bucket must not be public."
  }
  assert {
    condition     = local.web_bucket_policy.Statement[1].Principal.Service == "cloudfront.amazonaws.com" && local.web_bucket_policy.Statement[1].Condition.StringEquals["AWS:SourceArn"] == aws_cloudfront_distribution.web.arn
    error_message = "Web bucket reads only from the named distribution."
  }
  assert {
    condition     = aws_cloudfront_origin_access_control.web.signing_behavior == "always" && aws_cloudfront_origin_access_control.web.signing_protocol == "sigv4"
    error_message = "OAC must sign every request."
  }
  assert {
    condition     = one(aws_cloudfront_distribution.web.default_cache_behavior).viewer_protocol_policy == "redirect-to-https"
    error_message = "HTTPS only."
  }
  assert {
    condition     = length(aws_cloudfront_distribution.web.origin) == 1
    error_message = "The CDN serves only static assets (no API or case-data origin)."
  }
}

run "lambdas_are_sized_for_speed_and_fail_closed" {
  command = apply
  assert {
    condition     = aws_lambda_function.api.memory_size == 1769 && aws_lambda_function.api.timeout == 20
    error_message = "API runs at 1769 MB (one vCPU) / 20 s."
  }
  assert {
    condition     = aws_lambda_function.worker.memory_size == 1769 && aws_lambda_function.worker.timeout == 780
    error_message = "Worker runs at 1769 MB (one vCPU) / 780 s."
  }
  assert {
    condition     = one(aws_lambda_function.worker.architectures) == "arm64" && aws_lambda_function.worker.runtime == "python3.12"
    error_message = "arm64 python3.12."
  }
  assert {
    condition     = aws_lambda_function.worker.environment[0].variables["DD_ENV"] == "prod" && aws_lambda_function.worker.environment[0].variables["DD_MODEL_MODE"] == "bedrock"
    error_message = "Cloud runs in prod mode (fake model refused)."
  }
  assert {
    condition     = aws_lambda_function.worker.environment[0].variables["DD_KILL_SWITCH"] == "true"
    error_message = "Kill switch is on by default: no paid inference until authorised."
  }
  assert {
    condition     = aws_lambda_function.worker.environment[0].variables["DD_MODEL_ID"] == "amazon.nova-lite-v1:0"
    error_message = "The worker uses the approved in-region model."
  }
  assert {
    condition     = aws_lambda_function_event_invoke_config.worker.maximum_retry_attempts == 0 && aws_lambda_function_event_invoke_config.worker.maximum_event_age_in_seconds <= 900
    error_message = "Async retries and event age are bounded."
  }
  assert {
    condition     = aws_cloudwatch_log_group.api.retention_in_days == 14 && aws_cloudwatch_log_group.worker.retention_in_days == 14 && aws_cloudwatch_log_group.access.retention_in_days == 14
    error_message = "14-day log retention."
  }
}

run "only_the_api_gets_the_session_key" {
  command = apply
  # The access rule itself (401 without a session on every route) is tested in tests/integration/test_access.py.
  assert {
    condition     = nonsensitive(length(aws_lambda_function.api.environment[0].variables["DD_SESSION_KEY"]) >= 32)
    error_message = "The API needs the session key, or it refuses to start."
  }
  assert {
    condition     = !contains(keys(aws_lambda_function.worker.environment[0].variables), "DD_SESSION_KEY")
    error_message = "The worker must not receive the session key."
  }
}

run "people_can_create_cognito_accounts" {
  command = apply
  assert {
    condition = (
      aws_cognito_user_pool.main.password_policy[0].minimum_length == 8 &&
      !aws_cognito_user_pool.main.password_policy[0].require_symbols
    )
    error_message = "Passwords need 8 characters and nothing else."
  }
  assert {
    condition     = !aws_cognito_user_pool.main.admin_create_user_config[0].allow_admin_create_user_only
    error_message = "Self sign-up is on."
  }
  assert {
    condition     = contains(aws_cognito_user_pool.main.auto_verified_attributes, "email") && one(aws_cognito_user_pool.main.account_recovery_setting[0].recovery_mechanism).name == "verified_email"
    error_message = "Email addresses are verified, and passwords are reset through them."
  }
  assert {
    condition = (
      aws_apigatewayv2_route.cognito_session.authorization_type == "JWT" &&
      aws_apigatewayv2_route.cognito_session.authorizer_id == aws_apigatewayv2_authorizer.jwt.id &&
      one(aws_apigatewayv2_route.cognito_session.authorization_scopes) == "diligence-api/access"
    )
    error_message = "API Gateway must verify the Cognito token on the exchange route."
  }
  assert {
    condition     = strcontains(one(one(aws_cloudfront_response_headers_policy.security.security_headers_config).content_security_policy).content_security_policy, " ${local.cognito_url} ")
    error_message = "The page must be able to reach Cognito's token address."
  }
  assert {
    condition     = !aws_cognito_user_pool_client.web.generate_secret && one(aws_cognito_user_pool_client.web.allowed_oauth_flows) == "code"
    error_message = "Public client, authorization code flow only."
  }
  assert {
    condition     = one(aws_cognito_user_pool_client.web.callback_urls) == "${local.web_origin}/"
    error_message = "Callback is the generated app URL."
  }
}

run "table_is_on_demand_and_protected" {
  command = apply
  assert {
    condition     = aws_dynamodb_table.main.billing_mode == "PAY_PER_REQUEST" && aws_dynamodb_table.main.deletion_protection_enabled
    error_message = "On-demand table with deletion protection."
  }
}

run "enabling_the_worker_flips_the_kill_switch" {
  command = apply
  variables {
    worker_enabled = true
  }
  assert {
    condition     = aws_lambda_function.worker.environment[0].variables["DD_KILL_SWITCH"] == "false"
    error_message = "worker_enabled=true must disable the kill switch."
  }
}
