"""Sign-in, and the session check for every other request.

* People sign in with their own Cognito account. API Gateway verifies the Cognito token on one route, where it is
  exchanged for a session of this app.
* Session tokens are HMAC-SHA256 signed and expire. Changing the session key ends every session.
* If the session key is not set, nobody can sign in.
* A synthetic identity header is accepted only with DD_ENV=local or test, and only from a loopback address.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import re
import time
from dataclasses import dataclass

from fastapi import Request

from common.settings import Settings

LOCAL_HEADER = "x-dd-local-user"
SESSION_SECONDS = 12 * 3600
_LOCAL_USER = re.compile(r"^[A-Za-z0-9-]{1,64}$")
_TOKEN = re.compile(r"^dd1\.[A-Za-z0-9_-]{1,400}\.[A-Za-z0-9_-]{43}$")


class Unauthenticated(Exception):
    pass


@dataclass(frozen=True)
class Principal:
    sub: str

    @property
    def actor(self) -> str:
        return f"user:{self.sub}"


# ---- session token ------------------------------------------------------------------------------
def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _sign(settings: Settings, payload: str) -> str:
    return _b64(hmac.new(settings.session_key.encode(), payload.encode(), hashlib.sha256).digest())


def issue_token(settings: Settings, sub: str) -> str:
    claims = {"sub": sub, "exp": int(time.time()) + SESSION_SECONDS}
    payload = _b64(json.dumps(claims, separators=(",", ":")).encode())
    return f"dd1.{payload}.{_sign(settings, payload)}"


def _verify_token(settings: Settings, token: str) -> Principal:
    if not settings.auth_configured or not _TOKEN.match(token):
        raise Unauthenticated
    _, payload, signature = token.split(".")
    if not hmac.compare_digest(_sign(settings, payload), signature):
        raise Unauthenticated
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))  # signed, so well formed
    if claims["exp"] <= time.time():
        raise Unauthenticated
    return Principal(sub=claims["sub"])


# ---- sign-in ------------------------------------------------------------------------------------
def exchange_cognito_token(request: Request, settings: Settings) -> str:
    """A session for the Cognito user whose access token API Gateway has just verified.

    The claims come from the gateway's own event, which a caller can't write to. They are there only on the route that
    has the authorizer, so any other way of reaching this code is refused.
    """
    event = request.scope.get("aws.event") or {}
    claims = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {}).get("claims", {})
    if not settings.auth_configured or claims.get("token_use") != "access" or not claims.get("sub"):
        raise Unauthenticated
    return issue_token(settings, claims["sub"])


# ---- every request --------------------------------------------------------------------------------
def is_loopback(request: Request) -> bool:
    host = request.client.host if request.client else ""
    if host == "testclient":  # Starlette's in-process test client
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def authenticate(request: Request, settings: Settings) -> Principal:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        return _verify_token(settings, token.strip())
    if settings.is_local and settings.storage == "local":
        user = request.headers.get(LOCAL_HEADER, "")
        if _LOCAL_USER.match(user) and is_loopback(request):
            return Principal(sub=f"local-{user}")
    raise Unauthenticated
