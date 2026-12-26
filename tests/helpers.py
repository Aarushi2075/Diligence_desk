"""Shared test helpers: local runtime + API client + synthetic room upload."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from api.app import create_app
from common.runtime import Runtime, build_runtime
from common.settings import load_settings
from tests.fixtures.generate import build_spec, render

USER = {"x-dd-local-user": "analyst1"}


def make_runtime(tmp: Path, model_factory: Any = None, **env: str) -> Runtime:
    s = load_settings(
        {
            "DD_ENV": "test",
            "DD_STORAGE": "local",
            "DD_MODEL_MODE": "fake",
            "DD_LOCAL_DIR": str(tmp),
            "DD_LOCAL_SIGNING_KEY": "test-key",
            "DD_LOCAL_API_BASE": "http://testserver",
            **env,
        }
    )
    return build_runtime(s, synchronous=True, model_factory=model_factory)


def client(rt: Runtime) -> TestClient:
    return TestClient(create_app(rt))


def upload_room(c: TestClient, case_id: str, files: dict[str, bytes], headers: dict[str, str] = USER) -> dict:
    meta = [
        {"filename": n, "content_type": "application/pdf" if n.endswith(".pdf") else "text/csv", "size": len(b)}
        for n, b in files.items()
    ]
    r = c.post(f"/cases/{case_id}/uploads", json={"files": meta}, headers=headers)
    assert r.status_code == 200, r.text
    tickets = r.json()["uploads"]
    for t in tickets:
        data = files[t["filename"]]
        rr = c.post("/local/upload", data=t["fields"], files={"file": (t["filename"], data)})
        assert rr.status_code == 204, rr.text
    r = c.post(
        f"/cases/{case_id}/uploads/complete", json={"upload_ids": [t["upload_id"] for t in tickets]}, headers=headers
    )
    assert r.status_code == 200, r.text
    return r.json()


def room_files(seed: int = 1, variant: str = "adverse") -> tuple[Any, dict[str, bytes]]:
    spec = build_spec(seed, variant)
    docs = render(spec)
    return spec, {fname: data for slot, (fname, data) in docs.items() if slot not in spec.missing_slots}


def run_case(
    c: TestClient, files: dict[str, bytes], name: str = "Synthetic case", headers: dict[str, str] = USER
) -> tuple[str, dict]:
    case = c.post("/cases", json={"name": name}, headers=headers).json()
    upload_room(c, case["case_id"], files, headers)
    r = c.post(f"/cases/{case['case_id']}/runs", headers={**headers, "idempotency-key": uuid.uuid4().hex})
    assert r.status_code == 202, r.text
    run_id = r.json()["run_id"]
    detail = c.get(f"/cases/{case['case_id']}/runs/{run_id}", headers=headers).json()
    return case["case_id"], detail
