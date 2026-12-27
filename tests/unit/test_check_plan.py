from scripts.check_plan import violations


def _plan(*changes):
    return {"resource_changes": [{"address": a, "type": t, "change": {"actions": acts}} for a, t, acts in changes]}


def test_updates_and_stateless_replacements_are_allowed():
    p = _plan(
        ("aws_lambda_function.api", "aws_lambda_function", ["update"]),
        ("aws_lambda_permission.apigw", "aws_lambda_permission", ["delete", "create"]),
        ("aws_s3_bucket.data", "aws_s3_bucket", ["no-op"]),
    )
    assert violations(p) == []


def test_data_and_identity_deletion_or_replacement_is_rejected():
    p = _plan(
        ("aws_dynamodb_table.main", "aws_dynamodb_table", ["delete"]),
        ("aws_cognito_user_pool.main", "aws_cognito_user_pool", ["delete", "create"]),
        ("aws_s3_bucket.data", "aws_s3_bucket", ["create", "delete"]),
    )
    assert violations(p) == [
        "delete: aws_dynamodb_table.main",
        "replace: aws_cognito_user_pool.main",
        "replace: aws_s3_bucket.data",
    ]
