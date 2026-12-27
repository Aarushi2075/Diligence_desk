# Non-secret deployment settings only.
output "web_url" { value = local.web_origin }
output "api_url" { value = aws_apigatewayv2_api.http.api_endpoint }
output "web_bucket" { value = aws_s3_bucket.web.bucket }
output "data_bucket" { value = aws_s3_bucket.data.bucket }
output "cognito_url" { value = local.cognito_url }
output "cognito_client_id" { value = aws_cognito_user_pool_client.web.id }
output "distribution_id" { value = aws_cloudfront_distribution.web.id }
