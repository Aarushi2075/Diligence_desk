"""Local stand-ins for S3's presigned upload and download. Mounted only with local storage; loopback callers only."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Request, UploadFile
from fastapi.responses import Response

from adapters.blobs import LocalBlobStore
from api.auth import is_loopback
from api.dependencies import CurrentRuntime
from api.errors import ApiError


async def _loopback_only(request: Request) -> None:
    if not is_loopback(request):
        raise ApiError(403, "FORBIDDEN", "Local storage endpoints are loopback-only.")


async def _local_blobs(rt: CurrentRuntime) -> LocalBlobStore:
    return rt.repo.blobs


Blobs = Annotated[LocalBlobStore, Depends(_local_blobs)]
router = APIRouter(prefix="/local", dependencies=[Depends(_loopback_only)], include_in_schema=False)


@router.post("/upload", status_code=204)
async def local_upload(
    blobs: Blobs,
    key: Annotated[str, Form()],
    policy: Annotated[str, Form()],
    file: UploadFile,
    content_type: Annotated[str, Form(alias="Content-Type")],
    signature: Annotated[str, Form(alias="x-dd-signature")],
) -> None:
    data = await file.read()
    try:
        blobs.verify_post(key, content_type, policy, signature, len(data))
    except PermissionError as exc:
        raise ApiError(403, "UPLOAD_REJECTED", str(exc)) from exc
    blobs.put(key, data, content_type)


@router.get("/blob")
def local_blob(blobs: Blobs, key: str, v: str, exp: int, sig: str) -> Response:
    try:
        blobs.verify_get(key, v, exp, sig)
    except PermissionError as exc:
        raise ApiError(403, "LINK_EXPIRED", "This link has expired; reopen the evidence.") from exc
    head = blobs.head(key)
    if head is None:
        raise ApiError(404, "NOT_FOUND", "Not found.")
    return Response(blobs.get(key), media_type=head.content_type)
