"""Create and list cases, and page through a case's audit trail."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from api import schemas
from api.dependencies import CurrentRuntime, CurrentUser, owned_case
from api.errors import ApiError
from common.logs import get_logger

log = get_logger("api")
router = APIRouter()


@router.post("/cases", response_model=schemas.CaseSummary, status_code=201)
def create_case(body: schemas.CaseCreate, user: CurrentUser, rt: CurrentRuntime) -> dict[str, Any]:
    case = rt.repo.create_case(user.sub, body.name.strip(), user.actor)
    log.info("case.created", case_id=case["case_id"])
    return case


@router.get("/cases", response_model=schemas.CaseList)
def list_cases(user: CurrentUser, rt: CurrentRuntime) -> dict[str, Any]:
    return {"cases": rt.repo.list_cases(user.sub)}


@router.get("/cases/{case_id}/audit", response_model=schemas.AuditPage, dependencies=[Depends(owned_case)])
def audit(
    case_id: str,
    user: CurrentUser,
    rt: CurrentRuntime,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[str | None, Query(max_length=120)] = None,
    newest_first: bool = False,
) -> dict[str, Any]:
    if cursor and not cursor.startswith("EVENT#"):
        raise ApiError(422, "INVALID_CURSOR", "Invalid cursor.")
    events, next_cursor = rt.repo.list_events(user.sub, case_id, limit=limit, cursor=cursor, newest_first=newest_first)
    return {"events": events, "next_cursor": next_cursor}
