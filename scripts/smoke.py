"""Post-deploy anonymous security and availability checks. No credentials, no case data, no Bedrock calls.

    uv run python scripts/smoke.py --web https://dxxxx.cloudfront.net \\
        --api https://xxxx.execute-api.ap-southeast-2.amazonaws.com --bucket <data-bucket-name>

Checks: HTTPS app shell; security headers; health; unauthenticated API calls denied (401) with the error envelope;
a forged token denied; CORS refuses an unknown origin; the private data bucket refuses anonymous list and read;
the static bucket is not directly readable (only via CloudFront).
"""

from __future__ import annotations

import argparse
import sys

import httpx

REGION = "ap-southeast-2"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--web", required=True)
    ap.add_argument("--api", required=True)
    ap.add_argument("--bucket", required=True, help="private data bucket name")
    ap.add_argument("--web-bucket", help="static web bucket name (direct access must be denied)")
    a = ap.parse_args()
    web, api = a.web.rstrip("/"), a.api.rstrip("/")
    results: list[tuple[str, bool, str]] = []
    c = httpx.Client(timeout=20, follow_redirects=False)

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    r = c.get(f"{web}/")
    check(
        "app shell over HTTPS",
        web.startswith("https://") and r.status_code == 200 and '<div id="root">' in r.text,
        str(r.status_code),
    )
    if web.startswith("https://"):
        r_http = c.get("http://" + web.removeprefix("https://") + "/")
        check("HTTP redirects to HTTPS", r_http.status_code in (301, 302, 307, 308), str(r_http.status_code))
    check("HSTS header", "strict-transport-security" in r.headers)
    check("CSP header", "content-security-policy" in r.headers)
    r = c.get(f"{api}/health")
    check("API health", r.status_code == 200 and r.json().get("status") == "ok", str(r.status_code))
    for path in ("/cases", "/cases/case_x/documents", "/cases/case_x/runs/run_x/report"):
        r = c.get(f"{api}{path}")
        check(f"unauthenticated GET {path} denied", r.status_code == 401, str(r.status_code))
    r = c.post(f"{api}/cases", json={"name": "x"})
    check("unauthenticated POST /cases denied", r.status_code == 401, str(r.status_code))
    r = c.get(f"{api}/not-a-route")
    check("unknown paths denied without a session", r.status_code == 401, str(r.status_code))
    r = c.post(f"{api}/session", json={"username": "smoke-check", "password": "not-the-password"})
    check("no sign-in with a shared password", r.status_code == 401, str(r.status_code))
    forged = "eyJhbGciOiJub25lIn0.eyJzdWIiOiJ4In0."
    for headers in ({}, {"authorization": f"Bearer {forged}"}):
        r = c.post(f"{api}/session/cognito", headers=headers)
        check(
            f"Cognito sign-in refused with {'a forged' if headers else 'no'} token",
            r.status_code == 401,
            str(r.status_code),
        )
    r = c.get(f"{api}/cases", headers={"authorization": f"Bearer {forged}"})
    check("forged token denied", r.status_code == 401, str(r.status_code))
    r = c.get(f"{api}/cases", headers={"x-dd-local-user": "intruder"})
    check("synthetic local identity refused in cloud", r.status_code == 401, str(r.status_code))
    r = c.options(f"{api}/cases", headers={"origin": "https://evil.example", "access-control-request-method": "GET"})
    check(
        "CORS refuses unknown origin",
        r.headers.get("access-control-allow-origin") not in ("*", "https://evil.example"),
        str(r.status_code),
    )
    s3 = f"https://{a.bucket}.s3.{REGION}.amazonaws.com"
    r = c.get(f"{s3}/")
    check("data bucket anonymous list denied", r.status_code == 403, str(r.status_code))
    r = c.get(f"{s3}/raw/x/y/z.pdf")
    check("data bucket anonymous read denied", r.status_code == 403, str(r.status_code))
    if a.web_bucket:
        r = c.get(f"https://{a.web_bucket}.s3.{REGION}.amazonaws.com/index.html")
        check("static bucket direct read denied", r.status_code == 403, str(r.status_code))

    for name, ok, detail in results:
        print(f"  {'ok ' if ok else 'XX '} {name}{f' ({detail})' if detail else ''}")
    bad = [n for n, ok, _ in results if not ok]
    print(f"\nSMOKE {'PASS' if not bad else 'FAIL'}: {len(results) - len(bad)}/{len(results)} checks")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
