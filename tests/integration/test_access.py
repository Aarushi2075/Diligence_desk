"""Sign-in and default-deny access. Offline: local storage, no AWS."""

from __future__ import annotations

import base64
import json
import re

import pytest
from fastapi.routing import APIRoute, iter_route_contexts

from api import auth
from api.app import LOCAL_ROUTES, PUBLIC_ROUTES
from common.settings import ConfigError, load_settings
from tests.helpers import USER, client, make_runtime

pytestmark = pytest.mark.integration
AUTH = {"DD_SESSION_KEY": "k" * 48}
PROD = {
    "DD_ENV": "prod",
    "DD_MODEL_MODE": "bedrock",
    "DD_STORAGE": "aws",
    "DD_TABLE_NAME": "t",
    "DD_DATA_BUCKET": "b",
    "DD_WORKER_FUNCTION": "w",
}


@pytest.fixture
def rt(tmp_path):
    return make_runtime(tmp_path, **AUTH)


@pytest.fixture
def api(rt):
    return client(rt)


def _bearer(token):
    return {"authorization": f"Bearer {token}"}


def test_every_route_except_health_and_sign_in_needs_a_session(rt, api):
    """Walks the real route table, so a route added later without protection fails here."""
    checked = 0
    for route in iter_route_contexts(api.app.routes):
        for method in getattr(route, "methods", None) or ():
            if method in ("HEAD", "OPTIONS") or (method, route.path) in PUBLIC_ROUTES | LOCAL_ROUTES:
                continue
            path = re.sub(r"\{[^}]+\}", "case_" + "0" * 20, route.path)
            r = api.request(method, path)
            assert r.status_code == 401, f"{method} {route.path} answered {r.status_code} without a session"
            assert r.json()["error"]["code"] == "UNAUTHENTICATED"
            checked += isinstance(route.original_route, APIRoute)
    assert checked >= 13
    assert api.get("/not-a-route").status_code == 401
    assert api.delete("/cases").status_code == 401
    assert {("GET", "/health"), ("POST", "/session/cognito")} == PUBLIC_ROUTES


def _gateway_event(claims=None):
    """What API Gateway sends for POST /session/cognito; `claims` is there only if its authorizer accepted a token."""
    context = {"http": {"method": "POST", "path": "/session/cognito", "sourceIp": "203.0.113.9"}, "stage": "$default"}
    if claims is not None:
        context["authorizer"] = {"jwt": {"claims": claims, "scopes": None}}
    return {
        "version": "2.0",
        "routeKey": "POST /session/cognito",
        "rawPath": "/session/cognito",
        "rawQueryString": "",
        "headers": {"host": "x"},
        "requestContext": context,
        "isBase64Encoded": False,
    }


def test_a_verified_cognito_user_gets_a_session_for_their_own_cases_only(rt, api):
    from mangum import Mangum

    handler = Mangum(api.app, lifespan="off")
    tokens = {}
    for sub in ("user-a", "user-b"):
        r = handler(_gateway_event({"sub": sub, "token_use": "access"}), None)
        assert r["statusCode"] == 200
        tokens[sub] = _bearer(json.loads(r["body"])["access_token"])
    cid = api.post("/cases", json={"name": "A"}, headers=tokens["user-a"]).json()["case_id"]
    assert [c["case_id"] for c in api.get("/cases", headers=tokens["user-a"]).json()["cases"]] == [cid]
    assert api.get("/cases", headers=tokens["user-b"]).json()["cases"] == []
    assert api.get(f"/cases/{cid}/documents", headers=tokens["user-b"]).status_code == 404
    assert api.get("/cases", headers=USER).json()["cases"] == []  # a local identity is another owner too


def test_the_cognito_exchange_trusts_only_the_gateway(rt, api):
    from mangum import Mangum

    handler = Mangum(api.app, lifespan="off")
    for claims in (None, {}, {"sub": "x"}, {"sub": "x", "token_use": "id"}, {"token_use": "access"}):
        assert handler(_gateway_event(claims), None)["statusCode"] == 401, claims
    forged = {"authorization": "Bearer eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0.", "x-amzn-request-context": "{}"}
    body = {"sub": "x", "token_use": "access"}
    assert api.post("/session/cognito", headers=forged, json=body).status_code == 401


def test_forged_tampered_and_expired_tokens_are_refused(rt, api, monkeypatch):
    good = auth.issue_token(rt.settings, "user-a")
    assert api.get("/cases", headers=_bearer(good)).status_code == 200
    _, payload, sig = good.split(".")
    claims = json.loads(base64.urlsafe_b64decode(payload + "=="))
    other = base64.urlsafe_b64encode(json.dumps({**claims, "sub": "intruder"}).encode()).rstrip(b"=").decode()
    for bad in ("", "x", "eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0.", f"dd1.{other}.{sig}", f"dd1.{payload}.{'A' * 43}"):
        assert api.get("/cases", headers=_bearer(bad)).status_code == 401, bad[:12]
    now = auth.time.time()
    monkeypatch.setattr(auth.time, "time", lambda: now + auth.SESSION_SECONDS + 1)
    assert api.get("/cases", headers=_bearer(good)).status_code == 401


def test_changing_the_key_ends_existing_sessions(tmp_path, rt):
    token = auth.issue_token(rt.settings, "user-a")
    changed = client(make_runtime(tmp_path, DD_SESSION_KEY="z" * 48))
    assert changed.get("/cases", headers=_bearer(token)).status_code == 401


def test_there_is_no_shared_password(api):
    assert api.post("/session", json={"username": "analyst", "password": "x"}).status_code == 401


def test_nobody_can_sign_in_without_a_session_key(tmp_path):
    from mangum import Mangum

    unset = make_runtime(tmp_path)
    c = client(unset)
    assert c.get("/cases", headers=_bearer(auth.issue_token(unset.settings, "user-a"))).status_code == 401
    verified = _gateway_event({"sub": "user-a", "token_use": "access"})
    assert Mangum(c.app, lifespan="off")(verified, None)["statusCode"] == 401


def test_prod_api_refuses_to_start_without_sign_in_and_ignores_the_local_identity():
    with pytest.raises(ConfigError, match="DD_SESSION_KEY"):
        load_settings(PROD).validate_auth()
    s = load_settings({**PROD, **AUTH}).validate_auth()
    assert AUTH["DD_SESSION_KEY"] not in repr(s)

    class Req:
        headers = USER
        scope: dict = {}  # noqa: RUF012
        client = type("C", (), {"host": "127.0.0.1"})()

    with pytest.raises(auth.Unauthenticated):
        auth.authenticate(Req(), s)


def test_refused_requests_still_carry_cors_for_the_app_only(api):
    r = api.get("/cases", headers={"origin": "http://127.0.0.1:5173"})
    assert r.status_code == 401 and r.headers["access-control-allow-origin"] == "http://127.0.0.1:5173"
    assert "access-control-allow-origin" not in api.get("/cases", headers={"origin": "https://evil.example"}).headers


def test_storage_internals_are_not_sent_to_the_browser(api):
    from tests.helpers import room_files, run_case

    _, files = room_files(1, "adverse")
    cid, detail = run_case(api, files)
    listed = api.get(f"/cases/{cid}/runs", headers=USER).json()["runs"][0]
    for run in (detail["run"], listed):
        assert not {"pk", "sk", "worker_token", "manifest_key", "idempotency_key"} & set(run)
    assert detail["case_name"] == "Synthetic case" and detail["arr_gap_limit_pct"] == "20"


def test_audit_can_be_read_newest_first(api):
    cid = api.post("/cases", json={"name": "Audit"}, headers=USER).json()["case_id"]
    files = {"files": [{"filename": "a.csv", "content_type": "text/csv", "size": 5}]}
    for _ in range(3):
        api.post(f"/cases/{cid}/uploads", json=files, headers=USER)
    seen, cursor = [], None
    while True:
        q = {"limit": 2, "newest_first": True, **({"cursor": cursor} if cursor else {})}
        page = api.get(f"/cases/{cid}/audit", params=q, headers=USER).json()
        seen += [e["id"] for e in page["events"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert len(seen) == 4 and seen == sorted(seen, reverse=True)


def test_large_responses_are_compressed_through_the_lambda_adapter(rt):
    """API Gateway does not compress. The Lambda response must be gzip, base64-flagged and intact."""
    import gzip

    from mangum import Mangum

    from api.app import create_app

    handler = Mangum(create_app(rt), lifespan="off")
    token = auth.issue_token(rt.settings, "poc-owner")
    for i in range(20):
        rt.repo.create_case("poc-owner", f"Case {i}", "user:poc-owner")
    event = {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": "/cases",
        "rawQueryString": "",
        "headers": {"authorization": f"Bearer {token}", "accept-encoding": "gzip", "host": "x"},
        "requestContext": {"http": {"method": "GET", "path": "/cases", "sourceIp": "203.0.113.9"}, "stage": "$default"},
        "isBase64Encoded": False,
    }
    r = handler(event, None)
    assert r["statusCode"] == 200 and r["isBase64Encoded"] and r["headers"]["content-encoding"] == "gzip"
    assert len(json.loads(gzip.decompress(base64.b64decode(r["body"])))["cases"]) == 20
    del event["headers"]["authorization"]
    assert handler(event, None)["statusCode"] == 401
