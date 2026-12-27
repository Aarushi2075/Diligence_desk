"""Reject a Terraform plan that would delete or replace data or identity resources.

terraform show -json tfplan > plan.json && python scripts/check_plan.py plan.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

PROTECTED_TYPES = {
    "aws_s3_bucket",
    "aws_s3_bucket_versioning",
    "aws_dynamodb_table",
    "aws_cognito_user_pool",
    "aws_cognito_user_pool_domain",
    "aws_cognito_user_pool_client",
    "aws_cloudwatch_log_group",
    "aws_cloudfront_distribution",
}


def violations(plan: dict[str, Any]) -> list[str]:
    out = []
    for rc in plan.get("resource_changes", []):
        actions = rc.get("change", {}).get("actions", [])
        if "delete" in actions and rc.get("type") in PROTECTED_TYPES:
            kind = "replace" if "create" in actions else "delete"
            out.append(f"{kind}: {rc['address']}")
    return out


def main() -> None:
    plan = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    bad = violations(plan)
    changes = [rc for rc in plan.get("resource_changes", []) if rc["change"]["actions"] != ["no-op"]]
    print(f"plan: {len(changes)} resource change(s)")
    for rc in changes:
        print(f"  {'/'.join(rc['change']['actions']):<16} {rc['address']}")
    if bad:
        print("REJECTED: plan would delete or replace protected data/identity resources:\n  " + "\n  ".join(bad))
        sys.exit(1)
    print("plan check ok: no protected resource is deleted or replaced")


if __name__ == "__main__":
    main()
