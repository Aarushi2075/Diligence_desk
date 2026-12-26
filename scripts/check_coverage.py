"""Enforce the floor: at least 90% branch coverage on calculations, citation checks and the gate."""

from __future__ import annotations

import json
import sys
from pathlib import Path

REQUIRED = {"backend/diligence/calculations.py", "backend/diligence/citations.py", "backend/diligence/gate.py"}
FLOOR = 90.0


def main() -> None:
    data = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    bad = []
    for path in sorted(REQUIRED):
        s = data["files"].get(path, {}).get("summary")
        if not s:
            bad.append(f"{path}: no coverage data")
            continue
        branches = s.get("num_branches", 0)
        pct = 100.0 * s.get("covered_branches", 0) / branches if branches else 100.0
        print(f"  {path}: {pct:.1f}% branch coverage ({s['covered_branches']}/{branches})")
        if pct < FLOOR:
            bad.append(f"{path}: {pct:.1f}% < {FLOOR}%")
    if bad:
        print("coverage floor FAILED:\n  " + "\n  ".join(bad))
        sys.exit(1)
    print(f"coverage floor ok (>= {FLOOR}% branches)")


if __name__ == "__main__":
    main()
