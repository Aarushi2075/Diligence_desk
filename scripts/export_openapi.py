"""Write the API's OpenAPI document to build/openapi.json (input for the frontend's generated types)."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]


def main() -> None:
    from api.app import create_app
    from common.runtime import build_runtime
    from common.settings import load_settings

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        s = load_settings({"DD_ENV": "local", "DD_LOCAL_DIR": tmp, "DD_LOCAL_SIGNING_KEY": "openapi-export"})
        spec = create_app(build_runtime(s)).openapi()
    out = ROOT / "build" / "openapi.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(spec, indent=2, sort_keys=True) + "\n")
    print(f"wrote {out.relative_to(ROOT)} ({len(spec['paths'])} paths)")


if __name__ == "__main__":
    main()
