# ---------------------------------------------------------------- Lambda functions (arm64, python3.12, ZIP)
locals {
  common_env = {
    DD_ENV             = "prod"
    DD_MODEL_MODE      = "bedrock"
    DD_MODEL_ID        = "amazon.nova-lite-v1:0" # the only model the app accepts
    DD_STORAGE         = "aws"
    DD_TABLE_NAME      = aws_dynamodb_table.main.name
    DD_DATA_BUCKET     = aws_s3_bucket.data.bucket
    DD_WORKER_FUNCTION = local.work_function
    DD_ALLOWED_ORIGIN  = local.web_origin
    DD_CONFIG_DIR      = "/var/task/config"
    DD_KILL_SWITCH     = var.worker_enabled ? "false" : "true"
    DD_LOG_SALT        = random_id.log_salt.hex
    DD_VERSION         = var.app_version
  }
  # The session key goes to the API only; the worker has no use for it.
  api_env = merge(local.common_env, { DD_SESSION_KEY = random_password.session_key.result })
}

resource "random_password" "session_key" {
  # Signs session tokens. Kept in the encrypted, private Terraform state and the API function only.
  length  = 48
  special = false
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${local.api_function}"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "worker" {
  name              = "/aws/lambda/${local.work_function}"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "access" {
  name              = "/aws/apigateway/${local.p}-access"
  retention_in_days = var.log_retention_days
}

resource "aws_lambda_function" "api" {
  function_name    = local.api_function
  role             = var.api_role_arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "api.handler.handler"
  filename         = var.lambda_zip
  source_code_hash = filebase64sha256(var.lambda_zip)
  memory_size      = 1769 # one full vCPU; billed per ms, so the shorter requests offset most of the cost
  timeout          = 20
  environment { variables = local.api_env }
  logging_config {
    log_format = "Text" # the app already emits one JSON object per line
    log_group  = aws_cloudwatch_log_group.api.name
  }
  depends_on = [aws_cloudwatch_log_group.api]
}

resource "aws_lambda_function" "worker" {
  function_name    = local.work_function
  role             = var.worker_role_arn
  runtime          = "python3.12"
  architectures    = ["arm64"]
  handler          = "worker.handler.handler"
  filename         = var.lambda_zip
  source_code_hash = filebase64sha256(var.lambda_zip)
  memory_size      = 1769 # one full vCPU for PDF parsing and evidence checks
  timeout          = 780  # app stops new work at 660 s and persists partial results
  environment { variables = local.common_env }
  logging_config {
    log_format = "Text"
    log_group  = aws_cloudwatch_log_group.worker.name
  }
  depends_on = [aws_cloudwatch_log_group.worker]
}

resource "aws_lambda_function_event_invoke_config" "worker" {
  # No automatic retries: a failed run is shown as interrupted and the analyst starts an explicit new run.
  function_name                = aws_lambda_function.worker.function_name
  maximum_retry_attempts       = 0
  maximum_event_age_in_seconds = 900
}

# ---------------------------------------------------------------- HTTP API
# The app itself refuses every request without a valid session, except GET /health and the sign-in route.
resource "aws_apigatewayv2_api" "http" {
  name          = "${local.p}-api"
  protocol_type = "HTTP"
  # CORS is answered by the app (allowed origin from DD_ALLOWED_ORIGIN); see the OPTIONS route below.
}

# Verifies Cognito access tokens (signature, issuer, client, expiry) before the app sees them.
resource "aws_apigatewayv2_authorizer" "jwt" {
  api_id           = aws_apigatewayv2_api.http.id
  name             = "cognito"
  authorizer_type  = "JWT"
  identity_sources = ["$request.header.Authorization"]
  jwt_configuration {
    issuer   = local.issuer
    audience = [aws_cognito_user_pool_client.web.id] # access tokens: checked against client_id
  }
}

resource "aws_apigatewayv2_integration" "api" {
  api_id                 = aws_apigatewayv2_api.http.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
  timeout_milliseconds   = 20000
}

resource "aws_apigatewayv2_route" "default" {
  api_id             = aws_apigatewayv2_api.http.id
  route_key          = "$default"
  target             = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type = "NONE"
}

resource "aws_apigatewayv2_route" "cognito_session" {
  # The only route that takes a Cognito token: the app exchanges it for a session of its own.
  api_id               = aws_apigatewayv2_api.http.id
  route_key            = "POST /session/cognito"
  target               = "integrations/${aws_apigatewayv2_integration.api.id}"
  authorization_type   = "JWT"
  authorizer_id        = aws_apigatewayv2_authorizer.jwt.id
  authorization_scopes = [local.api_scope]
}

resource "aws_apigatewayv2_route" "health" {
  api_id    = aws_apigatewayv2_api.http.id
  route_key = "GET /health"
  target    = "integrations/${aws_apigatewayv2_integration.api.id}"
}

resource "aws_apigatewayv2_route" "preflight" {
  api_id    = aws_apigatewayv2_api.http.id
  route_key = "OPTIONS /{proxy+}"
  target    = "integrations/${aws_apigatewayv2_integration.api.id}"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.http.id
  name        = "$default"
  auto_deploy = true
  default_route_settings {
    throttling_burst_limit = 60
    throttling_rate_limit  = 30
  }
  access_log_settings {
    destination_arn = aws_cloudwatch_log_group.access.arn
    # Metadata only: no headers, query strings or bodies.
    format = jsonencode({
      requestId = "$context.requestId", routeKey = "$context.routeKey", status = "$context.status",
      latencyMs = "$context.responseLatency", integrationError = "$context.integrationErrorMessage",
      authError = "$context.authorizer.error", ts = "$context.requestTime"
    })
  }
}

resource "aws_lambda_permission" "apigw" {
  statement_id  = "AllowHttpApi"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.http.execution_arn}/*/*"
}
