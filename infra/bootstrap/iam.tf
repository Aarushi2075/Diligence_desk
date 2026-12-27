# ---------------------------------------------------------------- deploy role (GitHub Actions, main only)
locals {
  deploy_trust = {
    Version = "2012-10-17"
    Statement = [{
      Sid       = "GitHubMainOnly"
      Effect    = "Allow"
      Principal = { Federated = local.oidc_arn }
      Action    = "sts:AssumeRoleWithWebIdentity"
      Condition = {
        StringEquals = {
          "${local.oidc_host}:aud" = "sts.amazonaws.com"
          "${local.oidc_host}:sub" = local.subject
        }
      }
    }]
  }

  s3_bucket_admin = [
    "s3:CreateBucket", "s3:ListBucket", "s3:GetBucket*", "s3:PutBucket*", "s3:DeleteBucketPolicy",
    "s3:GetAccelerateConfiguration", "s3:GetLifecycleConfiguration", "s3:PutLifecycleConfiguration",
    "s3:GetReplicationConfiguration", "s3:GetEncryptionConfiguration", "s3:PutEncryptionConfiguration",
    "s3:GetIntelligentTieringConfiguration", "s3:GetAnalyticsConfiguration", "s3:GetInventoryConfiguration",
    "s3:GetMetricsConfiguration",
  ]

  deploy_policy = {
    Version = "2012-10-17"
    Statement = [
      { Sid = "Identity", Effect = "Allow", Action = "sts:GetCallerIdentity", Resource = "*" },
      {
        Sid       = "StateList"
        Effect    = "Allow"
        Action    = "s3:ListBucket"
        Resource  = local.state_arn
        Condition = { StringLike = { "s3:prefix" = ["app/*", "app"] } }
      },
      {
        Sid      = "AppStateReadWrite"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:PutObject"]
        Resource = ["${local.state_arn}/${local.app_key}", "${local.state_arn}/${local.app_key}.tflock"]
      },
      {
        Sid      = "AppStateLockDelete"
        Effect   = "Allow"
        Action   = "s3:DeleteObject"
        Resource = "${local.state_arn}/${local.app_key}.tflock"
      },
      {
        Sid      = "AppBuckets"
        Effect   = "Allow"
        Action   = local.s3_bucket_admin
        Resource = ["arn:aws:s3:::${local.data_bucket}", "arn:aws:s3:::${local.web_bucket}"]
      },
      {
        Sid      = "PublishStaticAssets"
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:GetObject", "s3:DeleteObject"]
        Resource = "arn:aws:s3:::${local.web_bucket}/*"
      },
      {
        Sid      = "TableControlPlane"
        Effect   = "Allow"
        Resource = local.table_arn
        Action = [
          "dynamodb:CreateTable", "dynamodb:DescribeTable", "dynamodb:UpdateTable", "dynamodb:TagResource",
          "dynamodb:UntagResource", "dynamodb:ListTagsOfResource", "dynamodb:DescribeContinuousBackups",
          "dynamodb:UpdateContinuousBackups", "dynamodb:DescribeTimeToLive", "dynamodb:UpdateTimeToLive",
        ]
      },
      {
        Sid      = "Functions"
        Effect   = "Allow"
        Resource = ["${local.fn_arn}:${local.api_function}", "${local.fn_arn}:${local.work_function}"]
        Action = [
          "lambda:CreateFunction", "lambda:GetFunction", "lambda:GetFunctionConfiguration", "lambda:DeleteFunction",
          "lambda:UpdateFunctionCode", "lambda:UpdateFunctionConfiguration", "lambda:ListVersionsByFunction",
          "lambda:GetFunctionCodeSigningConfig", "lambda:AddPermission", "lambda:RemovePermission", "lambda:GetPolicy",
          "lambda:PutFunctionEventInvokeConfig", "lambda:UpdateFunctionEventInvokeConfig",
          "lambda:GetFunctionEventInvokeConfig", "lambda:DeleteFunctionEventInvokeConfig", "lambda:TagResource",
          "lambda:UntagResource", "lambda:ListTags", "lambda:GetFunctionConcurrency", "lambda:GetRuntimeManagementConfig",
        ]
      },
      {
        Sid       = "PassOnlyRuntimeRolesToLambda"
        Effect    = "Allow"
        Action    = "iam:PassRole"
        Resource  = [aws_iam_role.api.arn, aws_iam_role.worker.arn]
        Condition = { StringEquals = { "iam:PassedToService" = "lambda.amazonaws.com" } }
      },
      {
        Sid    = "LogGroups"
        Effect = "Allow"
        Action = [
          "logs:CreateLogGroup", "logs:PutRetentionPolicy", "logs:TagResource", "logs:UntagResource",
          "logs:ListTagsForResource", "logs:TagLogGroup", "logs:ListTagsLogGroup",
        ]
        Resource = [
          "${local.log_arn}:/aws/lambda/${local.p}-${var.env}-*", "${local.log_arn}:/aws/lambda/${local.p}-${var.env}-*:*",
          "${local.log_arn}:/aws/apigateway/${local.p}-${var.env}*", "${local.log_arn}:/aws/apigateway/${local.p}-${var.env}*:*",
        ]
      },
      {
        # Describe and API Gateway access-log delivery calls have no resource-level scoping.
        Sid    = "LogReadAndDelivery"
        Effect = "Allow"
        Action = [
          "logs:DescribeLogGroups", "logs:CreateLogDelivery", "logs:GetLogDelivery", "logs:UpdateLogDelivery",
          "logs:DeleteLogDelivery", "logs:ListLogDeliveries", "logs:PutResourcePolicy", "logs:DescribeResourcePolicies",
        ]
        Resource = "*"
      },
      {
        # HTTP API ARNs are ID-based; scoped to this region.
        Sid    = "HttpApi"
        Effect = "Allow"
        Action = ["apigateway:GET", "apigateway:POST", "apigateway:PATCH", "apigateway:PUT", "apigateway:DELETE", "apigateway:TagResource", "apigateway:UntagResource"]
        Resource = [
          "arn:aws:apigateway:${local.region}::/apis", "arn:aws:apigateway:${local.region}::/apis/*",
          "arn:aws:apigateway:${local.region}::/tags/*",
        ]
      },
      { Sid = "UserPoolCreate", Effect = "Allow", Action = "cognito-idp:CreateUserPool", Resource = "*" },
      {
        Sid      = "UserPoolConfig"
        Effect   = "Allow"
        Resource = "arn:aws:cognito-idp:${local.region}:${local.acct}:userpool/*"
        Action = [
          "cognito-idp:DescribeUserPool", "cognito-idp:UpdateUserPool", "cognito-idp:TagResource",
          "cognito-idp:UntagResource", "cognito-idp:ListTagsForResource", "cognito-idp:GetUserPoolMfaConfig",
          # Refreshing aws_cognito_managed_login_branding lists the pool's clients (found on the second live deploy).
          "cognito-idp:ListUserPoolClients",
          "cognito-idp:SetUserPoolMfaConfig", "cognito-idp:CreateUserPoolClient", "cognito-idp:DescribeUserPoolClient",
          "cognito-idp:UpdateUserPoolClient", "cognito-idp:DeleteUserPoolClient", "cognito-idp:CreateUserPoolDomain",
          "cognito-idp:DescribeUserPoolDomain", "cognito-idp:UpdateUserPoolDomain", "cognito-idp:DeleteUserPoolDomain",
          "cognito-idp:CreateResourceServer", "cognito-idp:DescribeResourceServer", "cognito-idp:UpdateResourceServer",
          "cognito-idp:DeleteResourceServer", "cognito-idp:CreateManagedLoginBranding",
          "cognito-idp:DescribeManagedLoginBranding", "cognito-idp:UpdateManagedLoginBranding",
          "cognito-idp:DeleteManagedLoginBranding", "cognito-idp:DescribeManagedLoginBrandingByClient",
        ]
      },
      { Sid = "DomainLookup", Effect = "Allow", Action = "cognito-idp:DescribeUserPoolDomain", Resource = "*" },
      {
        Sid    = "Cdn"
        Effect = "Allow"
        Resource = [
          "arn:aws:cloudfront::${local.acct}:distribution/*", "arn:aws:cloudfront::${local.acct}:origin-access-control/*",
          "arn:aws:cloudfront::${local.acct}:response-headers-policy/*",
        ]
        Action = [
          "cloudfront:CreateDistribution", "cloudfront:CreateDistributionWithTags", "cloudfront:GetDistribution",
          "cloudfront:GetDistributionConfig", "cloudfront:UpdateDistribution", "cloudfront:TagResource",
          "cloudfront:UntagResource", "cloudfront:ListTagsForResource", "cloudfront:CreateInvalidation",
          "cloudfront:GetInvalidation", "cloudfront:CreateOriginAccessControl", "cloudfront:GetOriginAccessControl",
          "cloudfront:UpdateOriginAccessControl", "cloudfront:DeleteOriginAccessControl",
          "cloudfront:CreateResponseHeadersPolicy", "cloudfront:GetResponseHeadersPolicy",
          "cloudfront:UpdateResponseHeadersPolicy", "cloudfront:DeleteResponseHeadersPolicy",
        ]
      },
      {
        Sid      = "CdnLookups"
        Effect   = "Allow"
        Action   = ["cloudfront:ListCachePolicies", "cloudfront:GetCachePolicy", "cloudfront:ListResponseHeadersPolicies", "cloudfront:ListOriginAccessControls"]
        Resource = "*"
      },
      # ---- explicit guard rails ------------------------------------------------------------------
      {
        Sid      = "DenyCaseObjectContents"
        Effect   = "Deny"
        Action   = ["s3:GetObject*", "s3:PutObject*", "s3:DeleteObject*", "s3:RestoreObject"]
        Resource = "arn:aws:s3:::${local.data_bucket}/*"
      },
      {
        Sid      = "DenyDestroyingData"
        Effect   = "Deny"
        Action   = ["s3:DeleteBucket", "dynamodb:DeleteTable", "dynamodb:DeleteBackup", "cognito-idp:DeleteUserPool"]
        Resource = "*"
      },
      {
        Sid    = "DenyTableData"
        Effect = "Deny"
        Action = [
          "dynamodb:GetItem", "dynamodb:BatchGetItem", "dynamodb:Query", "dynamodb:Scan", "dynamodb:PutItem",
          "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:BatchWriteItem", "dynamodb:ExportTableToPointInTime",
        ]
        Resource = "*"
      },
      {
        Sid      = "DenyIdentities"
        Effect   = "Deny"
        Action   = ["cognito-idp:Admin*", "cognito-idp:ListUsers*", "cognito-idp:SignUp"]
        Resource = "*"
      },
      {
        Sid    = "DenyIamChanges"
        Effect = "Deny"
        Action = [
          "iam:Create*", "iam:Delete*", "iam:Put*", "iam:Attach*", "iam:Detach*", "iam:Update*", "iam:Tag*",
          "iam:Untag*", "iam:SetDefaultPolicyVersion", "iam:AddClientIDToOpenIDConnectProvider",
        ]
        Resource = "*"
      },
      {
        Sid      = "DenyBootstrapAndInference"
        Effect   = "Deny"
        Action   = ["bedrock:*", "lambda:InvokeFunction"]
        Resource = "*"
      },
    ]
  }
}

resource "aws_iam_role" "deploy" {
  name                 = "${local.p}-${var.env}-deploy"
  description          = "GitHub Actions deploy role: main branch of ${var.github_owner}/${var.github_repo} only."
  assume_role_policy   = jsonencode(local.deploy_trust)
  max_session_duration = 3600
}

resource "aws_iam_role_policy" "deploy" {
  name   = "deploy-app"
  role   = aws_iam_role.deploy.id
  policy = jsonencode(local.deploy_policy)
}

# ---------------------------------------------------------------- runtime roles (deploy role can only pass them)
locals {
  lambda_trust = {
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
      Condition = { StringEquals = { "aws:SourceAccount" = local.acct } }
    }]
  }
  table_rw = [
    "dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:DeleteItem", "dynamodb:Query",
    "dynamodb:BatchGetItem", "dynamodb:BatchWriteItem", "dynamodb:ConditionCheckItem",
  ]
  bucket = "arn:aws:s3:::${local.data_bucket}"

  api_policy = {
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "OwnLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${local.log_arn}:/aws/lambda/${local.api_function}:*"
      },
      { Sid = "Table", Effect = "Allow", Action = local.table_rw, Resource = local.table_arn },
      # Without ListBucket, S3 answers 403 (not 404) for a missing object, so "not uploaded yet" looks like an error.
      { Sid = "CaseObjectsExist", Effect = "Allow", Action = "s3:ListBucket", Resource = local.bucket },
      {
        # Presigned upload POSTs are signed by this role (raw/ only); manifests and report snapshots are written here.
        Sid      = "CaseObjectsWrite"
        Effect   = "Allow"
        Action   = ["s3:PutObject"]
        Resource = ["${local.bucket}/raw/*", "${local.bucket}/manifests/*", "${local.bucket}/reports/*"]
      },
      {
        Sid      = "CaseObjectsRead"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:GetObjectVersion"]
        Resource = ["${local.bucket}/raw/*", "${local.bucket}/derived/*", "${local.bucket}/manifests/*", "${local.bucket}/reports/*"]
      },
      {
        Sid      = "StartWorkerOnly"
        Effect   = "Allow"
        Action   = "lambda:InvokeFunction"
        Resource = "${local.fn_arn}:${local.work_function}"
      },
      { Sid = "NoInference", Effect = "Deny", Action = "bedrock:*", Resource = "*" },
    ]
  }

  # Australian profile for Claude Haiku 5.5 and the two regions it can run in.
  haiku_profile_arn = "arn:aws:bedrock:${local.region}:${local.acct}:inference-profile/au.anthropic.claude-haiku-5-5"
  haiku_model_arns  = [for r in [local.region, "ap-southeast-4"] : "arn:aws:bedrock:${r}::foundation-model/anthropic.claude-haiku-5-5"]

  worker_policy = {
    Version = "2012-10-17"
    Statement = [
      {
        Sid      = "OwnLogs"
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${local.log_arn}:/aws/lambda/${local.work_function}:*"
      },
      { Sid = "Table", Effect = "Allow", Action = local.table_rw, Resource = local.table_arn },
      # Without ListBucket, S3 answers 403 (not 404) for a missing object: the parse-cache lookup then failed every
      # document as "could not be parsed" on its first ingest (found on the first live deploy).
      { Sid = "CaseObjectsExist", Effect = "Allow", Action = "s3:ListBucket", Resource = local.bucket },
      {
        Sid      = "CaseObjects"
        Effect   = "Allow"
        Action   = ["s3:GetObject", "s3:GetObjectVersion", "s3:PutObject"]
        Resource = "${local.bucket}/*"
      },
      {
        # Exactly one direct regional foundation model; Converse uses bedrock:InvokeModel.
        Sid      = "ApprovedModelOnly"
        Effect   = "Allow"
        Action   = ["bedrock:InvokeModel"]
        Resource = local.model_arn
      },
      {
        # Claude Haiku 5.5 through its Australian profile only (Sydney and Melbourne).
        Sid      = "ApprovedProfile"
        Effect   = "Allow"
        Action   = ["bedrock:InvokeModel"]
        Resource = local.haiku_profile_arn
      },
      {
        # The profile needs its models allowed too; the condition stops anyone calling them outside the profile.
        Sid       = "ApprovedProfileModels"
        Effect    = "Allow"
        Action    = ["bedrock:InvokeModel"]
        Resource  = local.haiku_model_arns
        Condition = { StringEquals = { "bedrock:InferenceProfileArn" = local.haiku_profile_arn } }
      },
      {
        Sid         = "NoOtherModelsOrProfiles"
        Effect      = "Deny"
        Action      = "bedrock:*"
        NotResource = concat([local.model_arn, local.haiku_profile_arn], local.haiku_model_arns)
      },
    ]
  }
}

resource "aws_iam_role" "api" {
  name               = "${local.api_function}-role"
  assume_role_policy = jsonencode(local.lambda_trust)
}

resource "aws_iam_role_policy" "api" {
  name   = "api-runtime"
  role   = aws_iam_role.api.id
  policy = jsonencode(local.api_policy)
}

resource "aws_iam_role" "worker" {
  name               = "${local.work_function}-role"
  assume_role_policy = jsonencode(local.lambda_trust)
}

resource "aws_iam_role_policy" "worker" {
  name   = "worker-runtime"
  role   = aws_iam_role.worker.id
  policy = jsonencode(local.worker_policy)
}
