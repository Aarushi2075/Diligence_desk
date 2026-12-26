"""API behaviour outside the main journey: limits, interrupted and failed starts, conflicts and error responses."""

from __future__ import annotations

import json
import uuid

import pytest

from tests.helpers import USER, client, make_runtime, room_files, run_case, upload_room

pytestmark = pytest.mark.integration
OWNER = "local-analyst1"
CSV = b"Title\nA,B\n1,2\n"
REASON = "Checked against the cited page."


class Recorder:
    """Accepts jobs without running them, so runs stay QUEUED."""

    def __init__(self):
        self.events = []

    def invoke(self, payload):
        self.events.append(payload)


class Broken:
    def invoke(self, payload):
        raise RuntimeError("worker unavailable")


@pytest.fixture
def rt(tmp_path):
    return make_runtime(tmp_path)


@pytest.fixture
def api(rt):
    return client(rt)


def _case(api, name="Edge"):
    return api.post("/cases", json={"name": name}, headers=USER).json()["case_id"]


def _start(api, cid, key=None):
    return api.post(f"/cases/{cid}/runs", headers={**USER, "idempotency-key": key or uuid.uuid4().hex})


def _code(r):
    return r.json()["error"]["code"]


def _audit(api, cid):
    events = api.get(f"/cases/{cid}/audit", params={"limit": 200}, headers=USER).json()["events"]
    return [e["type"] for e in events]


def _update(rt, pk, sk, **fields):
    rt.repo.kv.put({**(rt.repo.kv.get(pk, sk) or {"pk": pk, "sk": sk}), **fields})


def test_an_expired_lease_shows_as_interrupted_and_frees_the_case(rt, api):
    rt.invoker = Recorder()
    cid = _case(api)
    rid = _start(api, cid).json()["run_id"]
    assert _code(_start(api, cid)) == "RUN_ACTIVE"
    pk = rt.repo.case_pk(OWNER, cid)
    _update(rt, pk, f"RUN#{rid}", lease_until=0)

    detail = api.get(f"/cases/{cid}/runs/{rid}", headers=USER).json()
    assert detail["interrupted"] and detail["run"]["abort_reason"] == "INTERRUPTED"
    assert (detail["run"]["status"], detail["run"]["gate"]) == ("INCOMPLETE", "FLAG")
    assert api.get(f"/cases/{cid}/runs", headers=USER).json()["runs"][0]["status"] == "INCOMPLETE"
    assert api.get("/cases", headers=USER).json()["cases"][0]["latest_status"] == "INCOMPLETE"
    assert _audit(api, cid).count("RUN_INTERRUPTED") == 1
    assert _start(api, cid).status_code == 202


def test_a_run_that_cannot_be_queued_fails_visibly_and_frees_the_case(rt, api):
    rt.invoker = Broken()
    cid = _case(api)
    first = _start(api, cid)
    assert first.status_code == 202
    assert (first.json()["status"], first.json()["error_code"]) == ("FAILED", "ENQUEUE_FAILED")
    assert "RUN_ENQUEUE_FAILED" in _audit(api, cid)
    rt.invoker = Recorder()
    assert _start(api, cid).json()["status"] == "QUEUED"


def test_an_upload_whose_parsing_cannot_be_queued_is_reported(rt, api):
    rt.invoker = Broken()
    cid = _case(api)
    files = [{"filename": "01 - A.csv", "content_type": "text/csv", "size": len(CSV)}]
    ticket = api.post(f"/cases/{cid}/uploads", json={"files": files}, headers=USER).json()["uploads"][0]
    done = {"upload_ids": [ticket["upload_id"]]}
    missing = api.post(f"/cases/{cid}/uploads/complete", json=done, headers=USER)
    assert (missing.status_code, _code(missing)) == (422, "UPLOAD_NOT_FOUND")
    api.post("/local/upload", data=ticket["fields"], files={"file": ("a", CSV)})
    r = api.post(f"/cases/{cid}/uploads/complete", json=done, headers=USER)
    assert (r.status_code, _code(r)) == (503, "ENQUEUE_FAILED")
    assert _code(_start(api, cid)) == "DOCUMENTS_NOT_READY"
    again = api.post(f"/cases/{cid}/uploads/complete", json=done, headers=USER)
    assert _code(again) == "ENQUEUE_FAILED"  # completing again asks for parsing again
    assert len(api.get(f"/cases/{cid}/documents", headers=USER).json()["documents"]) == 1


def test_concurrency_and_daily_limits(rt, api, tmp_path):
    rt.invoker = Recorder()
    cases = [_case(api, f"Case {i}") for i in range(3)]
    assert [_start(api, c).status_code for c in cases[:2]] == [202, 202]
    r = _start(api, cases[2])
    assert (r.status_code, _code(r)) == (429, "CONCURRENCY_LIMIT")

    paid = make_runtime(tmp_path / "paid", DD_MODEL_MODE="bedrock")
    paid.invoker = Recorder()
    c = client(paid)
    limits = paid.cfg.budget.paid_runs_per_utc_day
    cid = _case(c)
    assert _start(c, cid).status_code == 202
    quota = paid.repo.kv.query(f"USER#{OWNER}", "QUOTA#")[0]
    assert quota["count"] == 1
    _update(paid, quota["pk"], quota["sk"], count=limits.per_person)
    r = _start(c, _case(c))
    assert (r.status_code, _code(r)) == (429, "DAILY_LIMIT")
    # Another account has its own count, but everyone shares one total.
    other = {"x-dd-local-user": "analyst2"}
    first, second = (c.post("/cases", json={"name": n}, headers=other).json()["case_id"] for n in "ab")
    key = {**other, "idempotency-key": "another-analyst-1"}
    assert c.post(f"/cases/{first}/runs", headers=key).status_code == 202
    total = paid.repo.kv.query("SYSTEM#LEASES", "QUOTA#")[0]
    assert total["count"] == 2
    _update(paid, total["pk"], total["sk"], count=limits.everyone)
    r = c.post(f"/cases/{second}/runs", headers=key)
    assert (r.status_code, _code(r)) == (429, "DAILY_LIMIT") and "All checks" in r.json()["error"]["message"]


def test_two_versions_of_a_document_are_flagged_as_a_conflict(api):
    cid = _case(api)
    upload_room(api, cid, {"04 - Bank.csv": CSV})
    receipt = upload_room(api, cid, {"04 - Bank v2.csv": CSV + b"3,4\n", "05 - Other.csv": CSV + b"5,6\n"})
    assert {d["filename"]: d["conflict"] for d in receipt["receipts"]} == {
        "04 - Bank v2.csv": True,
        "05 - Other.csv": False,
    }
    docs = api.get(f"/cases/{cid}/documents", headers=USER).json()
    assert docs["completeness"]["conflicts"] == ["04"]
    assert not {"object_key", "version_id", "upload_id"} & set(docs["documents"][0])


def test_upload_limits(rt, api):
    cid = _case(api)

    def ask(*files):
        body = {"files": [{"filename": n, "content_type": t, "size": s} for n, t, s in files]}
        return api.post(f"/cases/{cid}/uploads", json=body, headers=USER)

    lim = rt.cfg.budget.limits
    assert _code(ask(("a.csv", "application/pdf", 5))) == "TYPE_MISMATCH"
    assert _code(ask(("a.csv", "text/csv", lim["max_file_bytes"] + 1))) == "FILE_TOO_LARGE"
    big = [(f"{i}.csv", "text/csv", lim["max_file_bytes"]) for i in range(6)]
    assert (ask(*big).status_code, _code(ask(*big))) == (429, "CASE_SIZE_LIMIT")
    upload_room(api, cid, {"01 - A.csv": CSV})
    many = [(f"{i}.csv", "text/csv", 5) for i in range(lim["max_files_per_case"])]
    assert (ask(*many).status_code, _code(ask(*many))) == (429, "FILE_LIMIT")


def test_results_wait_for_the_run_to_finish(rt, api):
    rt.invoker = Recorder()
    cid = _case(api)
    rid = _start(api, cid).json()["run_id"]
    assert _code(api.get(f"/cases/{cid}/runs/{rid}/report", headers=USER)) == "RUN_NOT_FINISHED"
    body = {"disposition": "ESCALATE", "reason": REASON, "expected_version": 1}
    assert _code(api.post(f"/cases/{cid}/runs/{rid}/disposition", json=body, headers=USER)) == "RUN_NOT_FINISHED"


def test_reviews_filter_reports_snapshot_once_and_changed_sources_are_refused(rt, api):
    _, files = room_files(1, "adverse")
    cid, detail = run_case(api, files)
    rid = detail["run"]["run_id"]

    def reviews(**params):
        return api.get(f"/cases/{cid}/reviews", params={"run_id": rid, **params}, headers=USER).json()["reviews"]

    everything = reviews()
    assert [r["priority"] for r in everything] == sorted(r["priority"] for r in everything)
    assert reviews(priority="P1") == [r for r in everything if r["priority"] == "P1"]
    assert reviews(status="CONFIRMED") == []

    before = _audit(api, cid).count("REPORT_SNAPSHOT")
    for _ in range(2):
        api.get(f"/cases/{cid}/runs/{rid}/report", headers=USER)
    first = _audit(api, cid).count("REPORT_SNAPSHOT")
    assert first == before + 1  # an unchanged report is not stored twice
    decision = {"action": "ESCALATE", "reason": REASON, "expected_version": 1}
    path = f"/cases/{cid}/reviews/{everything[0]['review_id']}/decisions"
    assert api.post(path, json=decision, headers=USER).json()["status"] == "ESCALATED"
    unexplained = {"action": "CONFIRM", "expected_version": 2}
    assert api.post(path, json=unexplained, headers=USER).json()["history"][-1]["reason"] == ""
    attachment = api.get(f"/cases/{cid}/runs/{rid}/report", headers=USER)
    assert attachment.headers["content-disposition"] == f'attachment; filename="{rid}.json"'
    assert _audit(api, cid).count("REPORT_SNAPSHOT") == first + 1

    ev = detail["evidence"][0]
    _update(rt, rt.repo.case_pk(OWNER, cid), f"DOC#{ev['doc_key']}", sha256="0" * 64)
    r = api.get(f"/cases/{cid}/runs/{rid}/evidence/{ev['eid']}", headers=USER)
    assert (r.status_code, _code(r)) == (409, "SOURCE_CHANGED")


def test_errors_share_one_envelope_and_unexpected_ones_reveal_nothing(rt, api, monkeypatch, capsys):
    cid = _case(api)
    unknown = "/cases/case_" + "0" * 20
    expected = [
        (api.get(unknown + "/documents", headers=USER), 404, "NOT_FOUND"),
        (api.get(f"/cases/{cid}/runs/bad-id", headers=USER), 404, "NOT_FOUND"),
        (api.get(f"/cases/{cid}/audit", params={"cursor": "META"}, headers=USER), 422, "INVALID_CURSOR"),
        (api.get(f"/cases/{cid}/audit", params={"limit": 0}, headers=USER), 422, "INVALID_PAYLOAD"),
        (api.post(f"/cases/{cid}/runs", headers=USER), 422, "IDEMPOTENCY_KEY_REQUIRED"),
        (api.post("/cases", json={"name": ""}, headers=USER), 422, "INVALID_PAYLOAD"),
        (api.delete("/cases", headers=USER), 405, "METHOD_NOT_ALLOWED"),
        (api.get("/nothing", headers=USER), 404, "NOT_FOUND"),
    ]
    for r, status, code in expected:
        assert (r.status_code, _code(r)) == (status, code), r.request.url
        assert set(r.json()["error"]) == {"code", "message", "request_id"}
        assert r.json()["error"]["request_id"] == r.headers["x-request-id"]
        assert r.headers["cache-control"] == "no-store" and r.headers["x-content-type-options"] == "nosniff"

    def fail(*_a, **_k):
        raise RuntimeError("private detail")

    monkeypatch.setattr(type(rt.repo), "list_cases", fail)
    r = api.get("/cases", headers=USER)
    assert (r.status_code, _code(r)) == (500, "INTERNAL") and "private" not in r.text


def test_the_access_log_records_the_route_not_the_path(api, monkeypatch):
    from api import app as module

    seen = []
    monkeypatch.setattr(module.log, "info", lambda event, **fields: seen.append({"event": event, **fields}))
    cid = _case(api)
    api.get(f"/cases/{cid}/documents", headers=USER)
    api.get("/nothing", headers=USER)
    logged = [e for e in seen if e["event"] == "request"]
    assert [(e["method"], e["path_template"], e["status_code"]) for e in logged[-2:]] == [
        ("GET", "/cases/{case_id}/documents", 200),
        ("GET", "unmatched", 404),
    ]
    assert cid not in json.dumps(logged)


def test_local_file_links_are_signed(api):
    cid = _case(api)
    files = [{"filename": "a.csv", "content_type": "text/csv", "size": 5}]
    ticket = api.post(f"/cases/{cid}/uploads", json={"files": files}, headers=USER).json()["uploads"][0]
    forged = {**ticket["fields"], "x-dd-signature": "0" * 64}
    r = api.post("/local/upload", data=forged, files={"file": ("a", CSV)})
    assert (r.status_code, _code(r)) == (403, "UPLOAD_REJECTED")
    q = {"key": ticket["fields"]["key"], "v": "", "exp": 1, "sig": "0"}
    assert _code(api.get("/local/blob", params=q)) == "LINK_EXPIRED"
