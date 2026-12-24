"""Blob storage contract with local-filesystem and S3 implementations.

Key prefixes keep data classes separate, so IAM can scope them:
    raw/<owner>/<case>/<upload_id>              original uploaded bytes
    derived/<owner>/<case>/<cache_key>.json     parse cache
    manifests/<owner>/<case>/<run>.json         frozen input manifest
    masks/<owner>/<case>/<run>/mapping.json     redaction mapping (never sent to the model)
    masked/<owner>/<case>/<run>/...             masked evidence sent to the model
    model/<owner>/<case>/<run>/...              model outputs
    reports/<owner>/<case>/<run>/<snap>.{html,json}
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import urlencode

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from common.settings import REGION

_SAFE_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]{0,400}$")


def _check_key(key: str) -> str:
    if not _SAFE_KEY.match(key) or ".." in key or "//" in key:
        raise ValueError("invalid object key")
    return key


@dataclass(frozen=True)
class BlobHead:
    size: int
    content_type: str
    version_id: str | None


@dataclass(frozen=True)
class PresignedPost:
    url: str
    fields: dict[str, str]


class BlobNotFound(Exception):
    pass


class BlobStore(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None: ...

    def get(self, key: str, version_id: str | None = None) -> bytes:
        """Raises BlobNotFound if the object, or that version of it, does not exist."""
        ...

    def head(self, key: str) -> BlobHead | None: ...

    def presign_post(self, key: str, content_type: str, max_bytes: int, expires: int) -> PresignedPost: ...

    def presign_get(self, key: str, expires: int, version_id: str | None, content_type: str) -> str: ...


class LocalBlobStore:
    """Files under a root directory. Signed URLs point at the local API's /local/* routes and, like S3's, carry an
    HMAC and a short expiry."""

    def __init__(self, root: Path, signing_key: bytes, api_base: str) -> None:
        self._root = root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._key = signing_key
        self._api = api_base.rstrip("/")

    def _paths(self, key: str) -> tuple[Path, Path]:
        """The object's file and the file that holds its content type."""
        path = (self._root / _check_key(key)).resolve()
        if self._root not in path.parents:
            raise ValueError("invalid object key")
        return path, path.with_name(path.name + ".meta")

    @staticmethod
    def _version(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()[:16]

    def put(self, key: str, data: bytes, content_type: str) -> None:
        path, meta = self._paths(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        meta.write_text(json.dumps({"content_type": content_type}))

    def get(self, key: str, version_id: str | None = None) -> bytes:
        path, _ = self._paths(key)
        if not path.exists():
            raise BlobNotFound(key)
        data = path.read_bytes()
        if version_id and self._version(data) != version_id:
            raise BlobNotFound(f"{key}@{version_id}")
        return data

    def head(self, key: str) -> BlobHead | None:
        path, meta = self._paths(key)
        if not path.exists():
            return None
        data = path.read_bytes()
        return BlobHead(len(data), json.loads(meta.read_text())["content_type"], self._version(data))

    def _sign(self, payload: str) -> str:
        return hmac.new(self._key, payload.encode(), hashlib.sha256).hexdigest()

    def presign_post(self, key: str, content_type: str, max_bytes: int, expires: int) -> PresignedPost:
        policy = {
            "key": _check_key(key),
            "content_type": content_type,
            "max_bytes": max_bytes,
            "exp": int(time.time()) + expires,
        }
        encoded = base64.urlsafe_b64encode(json.dumps(policy, sort_keys=True).encode()).decode()
        return PresignedPost(
            url=f"{self._api}/local/upload",
            fields={
                "key": key,
                "Content-Type": content_type,
                "policy": encoded,
                "x-dd-signature": self._sign(encoded),
            },
        )

    def verify_post(self, key: str, content_type: str, policy: str, signature: str, size: int) -> None:
        if not hmac.compare_digest(self._sign(policy), signature):
            raise PermissionError("bad signature")
        allowed = json.loads(base64.urlsafe_b64decode(policy))
        if allowed["exp"] < time.time():
            raise PermissionError("expired")
        if (key, content_type) != (allowed["key"], allowed["content_type"]):
            raise PermissionError("policy mismatch")
        if size > allowed["max_bytes"]:
            raise PermissionError("too large")

    def presign_get(self, key: str, expires: int, version_id: str | None, content_type: str) -> str:
        version, exp = version_id or "", int(time.time()) + expires
        signature = self._sign(f"{_check_key(key)}|{version}|{exp}")
        return f"{self._api}/local/blob?{urlencode({'key': key, 'v': version, 'exp': exp, 'sig': signature})}"

    def verify_get(self, key: str, version_id: str, exp: int, signature: str) -> None:
        if exp < time.time():
            raise PermissionError("expired")
        if not hmac.compare_digest(self._sign(f"{_check_key(key)}|{version_id}|{exp}"), signature):
            raise PermissionError("bad signature")


class S3BlobStore:
    def __init__(self, bucket: str) -> None:
        self._bucket = bucket
        # Presigned URLs must name the bucket's regional host: browsers would otherwise be redirected, which breaks
        # CORS, and the page's CSP allows only that host.
        self._s3 = boto3.client(
            "s3",
            region_name=REGION,
            endpoint_url=f"https://s3.{REGION}.amazonaws.com",
            config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
        )

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self._s3.put_object(
            Bucket=self._bucket, Key=_check_key(key), Body=data, ContentType=content_type, ServerSideEncryption="AES256"
        )

    def get(self, key: str, version_id: str | None = None) -> bytes:
        version = {"VersionId": version_id} if version_id else {}
        try:
            return self._s3.get_object(Bucket=self._bucket, Key=_check_key(key), **version)["Body"].read()
        except self._s3.exceptions.NoSuchKey as exc:
            raise BlobNotFound(key) from exc

    def head(self, key: str) -> BlobHead | None:
        try:
            response = self._s3.head_object(Bucket=self._bucket, Key=_check_key(key))
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                return None
            raise
        return BlobHead(response["ContentLength"], response.get("ContentType", ""), response.get("VersionId"))

    def presign_post(self, key: str, content_type: str, max_bytes: int, expires: int) -> PresignedPost:
        fields = {"Content-Type": content_type, "x-amz-server-side-encryption": "AES256"}
        post = self._s3.generate_presigned_post(
            Bucket=self._bucket,
            Key=_check_key(key),
            Fields=fields,
            Conditions=[*({k: v} for k, v in fields.items()), ["content-length-range", 1, max_bytes], {"key": key}],
            ExpiresIn=expires,
        )
        return PresignedPost(post["url"], post["fields"])

    def presign_get(self, key: str, expires: int, version_id: str | None, content_type: str) -> str:
        params: dict[str, Any] = {
            "Bucket": self._bucket,
            "Key": _check_key(key),
            "ResponseContentDisposition": "inline",
            "ResponseContentType": content_type,
        }
        if version_id:
            params["VersionId"] = version_id
        return self._s3.generate_presigned_url("get_object", Params=params, ExpiresIn=expires)
