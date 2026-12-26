"""Health and sign-in: the only public routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from api import schemas
from api.auth import SESSION_SECONDS, exchange_cognito_token
from api.dependencies import CurrentRuntime
from common.logs import get_logger

log = get_logger("api")
router = APIRouter()


@router.get("/health", response_model=schemas.Health)
def health(rt: CurrentRuntime) -> dict[str, Any]:
    return {"status": "ok", "version": rt.settings.version}


@router.post("/session/cognito", response_model=schemas.SessionOut)
def create_cognito_session(request: Request, rt: CurrentRuntime) -> dict[str, Any]:
    token = exchange_cognito_token(request, rt.settings)
    log.info("signin.ok")
    return {"access_token": token, "expires_in": SESSION_SECONDS}
