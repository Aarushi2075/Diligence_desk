"""Request dependencies shared by the routers."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Annotated

from fastapi import Depends, Request

from adapters.kv import Item
from api.auth import Principal, Unauthenticated
from common.runtime import Runtime

STORAGE_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="dd-api")  # parallel storage reads


async def _runtime(request: Request) -> Runtime:
    return request.app.state.runtime


async def _principal(request: Request) -> Principal:
    principal = getattr(request.state, "principal", None)
    if principal is None:  # the access check in api.app always sets it; never continue without one
        raise Unauthenticated
    return principal


CurrentRuntime = Annotated[Runtime, Depends(_runtime)]
CurrentUser = Annotated[Principal, Depends(_principal)]


def owned_case(case_id: str, user: CurrentUser, rt: CurrentRuntime) -> Item:
    """The case, if it belongs to the caller; otherwise 404. Every router under /cases/{case_id} depends on this."""
    return rt.repo.get_case(user.sub, case_id)


OwnedCase = Annotated[Item, Depends(owned_case)]
