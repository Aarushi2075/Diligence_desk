"""Authenticated end-to-end journey with a synthetic data room (never real files).

Local (fake model, free):   make dev   then   make journey
Deployed (owner only; uses Bedrock if the deployment is live, which costs money):
    DD_SMOKE_TOKEN=<session token of a signed-in browser tab> uv run python scripts/journey.py \
        --api https://<api-id>.execute-api.ap-southeast-2.amazonaws.com

Checks: case creation, presigned upload, parsing, run start (idempotent), a gate decided, evidence and report
available. Prints identifiers and counts only.
"""

from __future__ import annotations

import argparse
import os
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

from scripts.live_app import build_room, connect, get_report, ok, start_run, upload_room, wait_for_run  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default="http://127.0.0.1:8000")
    ap.add_argument("--variant", default="adverse", choices=["adverse", "positive"])
    ap.add_argument("--timeout", type=int, default=900)
    a = ap.parse_args()
    token = os.environ.get("DD_SMOKE_TOKEN")
    c = connect(a.api)
    c.headers.update({"authorization": f"Bearer {token}"} if token else {"x-dd-local-user": "journey"})

    files, key = build_room(a.variant, 1)
    case_id = upload_room(c, f"Smoke {a.variant} {uuid.uuid4().hex[:6]}", files)
    idempotency_key = uuid.uuid4().hex
    run_id = start_run(c, case_id, idempotency_key)
    if start_run(c, case_id, idempotency_key) != run_id:
        raise SystemExit("FAIL the same idempotency key started a second run")
    detail = wait_for_run(c, case_id, run_id, a.timeout)
    run, evidence = detail["run"], detail["evidence"]
    print(
        f"case {case_id} run {run_id}: status={run['status']} gate={run['gate']} mode={run['model_mode']} "
        f"findings={len(detail['findings'])} evidence={len(evidence)} reviews={len(detail['reviews'])}"
    )
    if evidence:
        ok(c.get(f"/cases/{case_id}/runs/{run_id}/evidence/{evidence[0]['eid']}"))
    get_report(c, case_id, run_id)
    matches = run["gate"] == key["expected_gate"]
    print(f"JOURNEY {'PASS' if matches else 'FAIL'}: the synthetic key expects {key['expected_gate']}")
    sys.exit(0 if matches else 1)


if __name__ == "__main__":
    main()
