"""Seed the local store with synthetic data rooms (never real files) for `make dev`.

Creates one adverse and one positive synthetic case for the local analyst if they have no cases yet.
Uploads go through the same API routes and parsing jobs the browser uses.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]


def main() -> None:
    from fastapi.testclient import TestClient
    from tests.helpers import room_files, upload_room

    from api.app import create_app
    from common.runtime import build_runtime
    from common.settings import load_settings

    s = load_settings()
    if s.env != "local":
        raise SystemExit("seed_local only runs with DD_ENV=local")
    headers = {"x-dd-local-user": "analyst"}
    c = TestClient(create_app(build_runtime(s, synchronous=True)))
    if c.get("/cases", headers=headers).json()["cases"]:
        print("seed: the local analyst already has cases; nothing to do")
        return
    for variant in ("adverse", "positive"):
        _, files = room_files(1, variant)
        case = c.post("/cases", json={"name": f"Synthetic {variant} room (seed 1)"}, headers=headers).json()
        upload_room(c, case["case_id"], files, headers)
        print(f"seed: {variant} room -> case {case['case_id']} ({len(files)} files)")


if __name__ == "__main__":
    main()
