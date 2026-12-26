"""Human decisions: resolve review items and record the outcome for a run."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends

from api import schemas
from api.dependencies import CurrentRuntime, CurrentUser, owned_case
from api.errors import ApiError
from api.routes.runs import public_run
from common.logs import get_logger
from diligence.models import ACTION_TO_STATUS, RESOLVED_REVIEW, TERMINAL_RUN, Disposition, Gate, ReviewAction

log = get_logger("api")
router = APIRouter(prefix="/cases/{case_id}", dependencies=[Depends(owned_case)])


@router.get("/reviews", response_model=schemas.ReviewList)
def reviews(
    case_id: str,
    user: CurrentUser,
    rt: CurrentRuntime,
    run_id: str | None = None,
    status: str | None = None,
    priority: str | None = None,
) -> dict[str, Any]:
    items = [
        r
        for r in rt.repo.list_reviews(user.sub, case_id, run_id)
        if (not status or r["status"] == status) and (not priority or r["priority"] == priority)
    ]
    return {"reviews": sorted(items, key=lambda r: (r["priority"], r["created_at"]))}


@router.post("/reviews/{review_id}/decisions", response_model=schemas.Open)
def decide(
    case_id: str, review_id: str, body: schemas.DecisionRequest, user: CurrentUser, rt: CurrentRuntime
) -> dict[str, Any]:
    review = rt.repo.decide_review(
        user.sub,
        case_id,
        review_id,
        expected_version=body.expected_version,
        action=body.action,
        reason=body.reason.strip(),
        actor=user.actor,
        new_status=ACTION_TO_STATUS[ReviewAction(body.action)],
    )
    log.info("review.decided", review_id=review_id, action=body.action)
    return review


@router.post("/runs/{run_id}/disposition", response_model=schemas.RunOut)
def disposition(
    case_id: str, run_id: str, body: schemas.DispositionRequest, user: CurrentUser, rt: CurrentRuntime
) -> dict[str, Any]:
    run = rt.repo.get_run(user.sub, case_id, run_id)
    if run["status"] not in TERMINAL_RUN:
        raise ApiError(409, "RUN_NOT_FINISHED", "Wait for the run to finish before recording a disposition.")
    if body.disposition == Disposition.CLEAR_FOR_NEXT_STAGE:
        is_open = any(r["status"] not in RESOLVED_REVIEW for r in rt.repo.list_reviews(user.sub, case_id, run_id))
        if run.get("gate") != Gate.PASS or is_open:
            raise ApiError(409, "CLEAR_NOT_ALLOWED", "Clearing requires a PASS gate and no open reviews.")
    decided = rt.repo.set_disposition(
        user.sub,
        case_id,
        run,
        expected_version=body.expected_version,
        disposition=body.disposition,
        reason=body.reason.strip(),
        actor=user.actor,
    )
    rt.repo.update_summary(user.sub, case_id, latest_disposition=body.disposition)
    log.info("disposition.set", disposition=body.disposition)
    return public_run(decided)
