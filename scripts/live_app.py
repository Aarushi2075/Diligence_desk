"""Shared by the scripts that drive a running app: build a synthetic room and take it through the API."""

from __future__ import annotations

import time
from typing import Any

import httpx

PARSE_SECONDS = 300
POLL_SECONDS = 2


def build_room(variant: str, seed: int) -> tuple[dict[str, bytes], dict[str, Any]]:
    """The files of an invented room (adverse, positive, pdf-adverse or pdf-positive) and its labelled key."""
    from tests.fixtures.generate import build_spec, labelled_key
    from tests.fixtures.pdf_room import build_pdf_room
    from tests.helpers import room_files

    if variant.startswith("pdf-"):
        room = build_pdf_room(seed, variant.removeprefix("pdf-"))
        return room.files, room.key
    return room_files(seed, variant)[1], labelled_key(build_spec(seed, variant))


def connect(api: str) -> httpx.Client:
    return httpx.Client(base_url=api, timeout=30, transport=httpx.HTTPTransport(retries=3))  # retries connecting only


def ok(r: httpx.Response) -> Any:
    if not r.is_success:
        raise SystemExit(f"FAIL {r.request.method} {r.request.url.path}: {r.status_code} {r.text[:200]}")
    return r.json() if r.content else {}


def upload_room(c: httpx.Client, name: str, files: dict[str, bytes]) -> str:
    """Create a case, upload the files and wait until they are read. Returns the case ID."""
    case_id = ok(c.post("/cases", json={"name": name}))["case_id"]
    kinds = {".pdf": "application/pdf", ".csv": "text/csv"}
    listing = [{"filename": n, "content_type": kinds[n[-4:]], "size": len(data)} for n, data in files.items()]
    tickets = ok(c.post(f"/cases/{case_id}/uploads", json={"files": listing}))["uploads"]
    with httpx.Client(timeout=60, transport=httpx.HTTPTransport(retries=3)) as storage:  # never sees the session
        for t in tickets:
            ok(storage.post(t["url"], data=t["fields"], files={"file": (t["filename"], files[t["filename"]])}))
    ok(c.post(f"/cases/{case_id}/uploads/complete", json={"upload_ids": [t["upload_id"] for t in tickets]}))
    deadline = time.monotonic() + PARSE_SECONDS
    while ok(c.get(f"/cases/{case_id}/documents"))["completeness"]["parsing"]:
        if time.monotonic() > deadline:
            raise SystemExit(f"FAIL the documents were not read within {PARSE_SECONDS} s")
        time.sleep(POLL_SECONDS)
    return case_id


def start_run(c: httpx.Client, case_id: str, idempotency_key: str) -> str:
    return ok(c.post(f"/cases/{case_id}/runs", headers={"idempotency-key": idempotency_key}))["run_id"]


def wait_for_run(c: httpx.Client, case_id: str, run_id: str, timeout: int) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while (detail := ok(c.get(f"/cases/{case_id}/runs/{run_id}")))["run"]["status"] in ("QUEUED", "RUNNING"):
        if time.monotonic() > deadline:
            raise SystemExit(f"FAIL the run did not finish within {timeout} s")
        time.sleep(POLL_SECONDS)
    return detail


def get_report(c: httpx.Client, case_id: str, run_id: str) -> dict[str, Any]:
    return ok(c.get(f"/cases/{case_id}/runs/{run_id}/report"))
