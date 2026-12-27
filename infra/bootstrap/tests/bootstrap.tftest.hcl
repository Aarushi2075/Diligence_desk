# Offline policy assertions (mock provider: no AWS calls, no credentials).
mock_provider "aws" {}

variables {
  aws_account_id    = "123456789012"
  github_owner      = "example-owner"
  github_repo       = "example-repo"
  state_bucket_name = "example-tfstate-123456789012"
}

run "oidc_trust_is_pinned_to_main" {
  command = apply
  assert {
    condition     = local.deploy_trust.Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:sub"] == "repo:example-owner/example-repo:ref:refs/heads/main"
    error_message = "Deploy role must trust exactly the main branch subject."
  }
  assert {
    condition     = local.deploy_trust.Statement[0].Condition.StringEquals["token.actions.githubusercontent.com:aud"] == "sts.amazonaws.com"
    error_message = "Deploy role must pin the STS audience."
  }
  assert {
    condition     = length(local.deploy_trust.Statement) == 1 && !can(local.deploy_trust.Statement[0].Condition.StringLike)
    error_message = "No StringLike (wildcard) trust conditions."
  }
  assert {
    condition     = local.deploy_trust.Statement[0].Action == "sts:AssumeRoleWithWebIdentity"
    error_message = "Only web identity federation."
  }
}

run "state_bucket_is_private_encrypted_versioned" {
  command = apply
  assert {
    condition     = aws_s3_bucket_versioning.state.versioning_configuration[0].status == "Enabled"
    error_message = "State bucket must be versioned."
  }
  assert {
    condition     = one(one(aws_s3_bucket_server_side_encryption_configuration.state.rule).apply_server_side_encryption_by_default).sse_algorithm == "AES256"
    error_message = "State bucket must be encrypted."
  }
  assert {
    condition = alltrue([
      aws_s3_bucket_public_access_block.state.block_public_acls,
      aws_s3_bucket_public_access_block.state.block_public_policy,
      aws_s3_bucket_public_access_block.state.ignore_public_acls,
      aws_s3_bucket_public_access_block.state.restrict_public_buckets,
    ])
    error_message = "State bucket must block all public access."
  }
  assert {
    condition     = local.state_bucket_policy.Statement[0].Condition.Bool["aws:SecureTransport"] == "false" && local.state_bucket_policy.Statement[0].Effect == "Deny"
    error_message = "State bucket must deny non-TLS access."
  }
  assert {
    condition     = local.state_bucket_policy.Statement[1].Resource == "arn:aws:s3:::example-tfstate-123456789012/bootstrap/*"
    error_message = "Deploy role must be denied bootstrap state."
  }
}

run "deploy_policy_is_scoped" {
  command = apply
  assert {
    condition     = alltrue([for s in local.deploy_policy.Statement : s.Effect == "Deny" || !contains(flatten([s.Action]), "*")])
    error_message = "No Allow statement may grant Action \"*\"."
  }
  assert {
    condition     = !anytrue([for s in local.deploy_policy.Statement : s.Effect == "Allow" && anytrue([for a in flatten([s.Action]) : can(regex("^(iam|bedrock|sts:AssumeRole$)", a)) && a != "iam:PassRole"])])
    error_message = "Deploy role may not be granted IAM changes or Bedrock."
  }
  assert {
    condition     = one([for s in local.deploy_policy.Statement : s if s.Sid == "PassOnlyRuntimeRolesToLambda"]).Condition.StringEquals["iam:PassedToService"] == "lambda.amazonaws.com"
    error_message = "PassRole must be limited to the Lambda service."
  }
  assert {
    condition     = one([for s in local.deploy_policy.Statement : s if s.Sid == "AppStateLockDelete"]).Resource == "arn:aws:s3:::example-tfstate-123456789012/app/terraform.tfstate.tflock"
    error_message = "Lock deletion only on the lock object."
  }
  assert {
    condition     = one([for s in local.deploy_policy.Statement : s if s.Sid == "DenyCaseObjectContents"]).Resource == "arn:aws:s3:::diligence-desk-data-123456789012-demo/*"
    error_message = "Deploy role must be kept away from case object contents."
  }
}

run "worker_can_invoke_only_the_approved_model" {
  command = apply
  assert {
    condition     = one([for s in local.worker_policy.Statement : s if s.Sid == "ApprovedModelOnly"]).Resource == "arn:aws:bedrock:ap-southeast-2::foundation-model/amazon.nova-lite-v1:0"
    error_message = "Worker model access must be the exact Sydney model ARN."
  }
  assert {
    condition     = !anytrue([for s in local.worker_policy.Statement : s.Effect == "Allow" && can(regex("\\*", jsonencode(lookup(s, "Resource", "")))) && anytrue([for a in flatten([s.Action]) : startswith(a, "bedrock:")])])
    error_message = "No wildcard model access."
  }
  assert {
    condition     = !anytrue([for s in local.api_policy.Statement : s.Effect == "Allow" && anytrue([for a in flatten([s.Action]) : startswith(a, "bedrock:")])])
    error_message = "The API role never calls a model."
  }
  assert {
    condition     = one([for s in local.api_policy.Statement : s if s.Sid == "StartWorkerOnly"]).Resource == "arn:aws:lambda:ap-southeast-2:123456789012:function:diligence-desk-demo-worker"
    error_message = "API may invoke only its worker."
  }
}

run "worker_haiku_access_is_the_australian_profile_only" {
  command = apply
  assert {
    condition     = one([for s in local.worker_policy.Statement : s if s.Sid == "ApprovedProfile"]).Resource == "arn:aws:bedrock:ap-southeast-2:123456789012:inference-profile/au.anthropic.claude-haiku-5-5"
    error_message = "Only the Australian Claude Haiku 5.5 profile may be called."
  }
  assert {
    condition = one([for s in local.worker_policy.Statement : s if s.Sid == "ApprovedProfileModels"]).Resource == [
      "arn:aws:bedrock:ap-southeast-2::foundation-model/anthropic.claude-haiku-5-5",
      "arn:aws:bedrock:ap-southeast-4::foundation-model/anthropic.claude-haiku-5-5",
    ]
    error_message = "The profile may route to Sydney and Melbourne only."
  }
  assert {
    condition     = one([for s in local.worker_policy.Statement : s if s.Sid == "ApprovedProfileModels"]).Condition.StringEquals["bedrock:InferenceProfileArn"] == local.haiku_profile_arn
    error_message = "The models may be called only through the approved profile."
  }
  assert {
    condition     = length(one([for s in local.worker_policy.Statement : s if s.Sid == "NoOtherModelsOrProfiles"]).NotResource) == 4
    error_message = "Every other model and profile stays denied."
  }
}

run "runtime_roles_get_404_for_missing_case_objects" {
  command = apply
  # S3 returns 403 instead of 404 for a missing key unless the caller has s3:ListBucket on the bucket.
  assert {
    condition     = one([for s in local.worker_policy.Statement : s if s.Sid == "CaseObjectsExist"]).Resource == "arn:aws:s3:::diligence-desk-data-123456789012-demo"
    error_message = "Worker needs s3:ListBucket on the data bucket (bucket ARN only) so the parse-cache lookup sees 404."
  }
  assert {
    condition     = one([for s in local.api_policy.Statement : s if s.Sid == "CaseObjectsExist"]).Resource == "arn:aws:s3:::diligence-desk-data-123456789012-demo"
    error_message = "API needs s3:ListBucket on the data bucket (bucket ARN only) so a missing upload is a 422, not a 500."
  }
  assert {
    condition     = one([for s in local.worker_policy.Statement : s if s.Sid == "CaseObjectsExist"]).Action == "s3:ListBucket"
    error_message = "CaseObjectsExist grants listing only."
  }
}

run "deploy_role_can_refresh_cognito_branding" {
  command = apply
  assert {
    condition     = contains(one([for s in local.deploy_policy.Statement : s if s.Sid == "UserPoolConfig"]).Action, "cognito-idp:ListUserPoolClients")
    error_message = "Refreshing the managed login branding needs cognito-idp:ListUserPoolClients on the user pool."
  }
  assert {
    condition     = one([for s in local.deploy_policy.Statement : s if s.Sid == "UserPoolConfig"]).Resource == "arn:aws:cognito-idp:ap-southeast-2:123456789012:userpool/*"
    error_message = "Cognito pool permissions stay scoped to this account's pools in Sydney."
  }
}

run "wildcard_subject_is_rejected" {
  command = plan
  variables {
    github_subject = "repo:example-owner/*"
  }
  expect_failures = [var.github_subject]
}

run "inference_profile_is_rejected" {
  command = plan
  variables {
    model_id = "apac.amazon.nova-lite-v1:0"
  }
  expect_failures = [var.model_id]
}

run "other_regions_are_rejected" {
  command = plan
  variables {
    region = "us-east-1"
  }
  expect_failures = [var.region]
}
