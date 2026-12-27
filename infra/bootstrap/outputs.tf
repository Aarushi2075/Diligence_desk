output "deploy_role_arn" {
  description = "Set as the GitHub repository variable AWS_DEPLOY_ROLE_ARN."
  value       = aws_iam_role.deploy.arn
}

output "oidc_subject" {
  description = "The exact subject the deploy role trusts."
  value       = local.subject
}

output "state_bucket" {
  value = aws_s3_bucket.state.bucket
}

output "app_tfvars" {
  description = "Non-secret inputs for infra/app (write to infra/app/demo.auto.tfvars, which is gitignored)."
  value = {
    aws_account_id  = local.acct
    name_prefix     = local.p
    env             = var.env
    api_role_arn    = aws_iam_role.api.arn
    worker_role_arn = aws_iam_role.worker.arn
    model_id        = var.model_id
  }
}

output "app_backend_hcl" {
  description = "Contents for infra/app/backend.hcl (gitignored)."
  value       = <<-EOT
    bucket       = "${aws_s3_bucket.state.bucket}"
    key          = "${local.app_key}"
    region       = "${local.region}"
    encrypt      = true
    use_lockfile = true
  EOT
}
