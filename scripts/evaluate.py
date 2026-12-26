"""Compare review runs against a labelled key.

Default (synthetic, offline, fake model): generate rooms for the given seeds and variants, run each end to end
through the local runtime, and compare with the key computed from the generating parameters.

    uv run python scripts/evaluate.py --seeds 1 2 3

Owner mode: compare an exported report JSON (Decision and report -> Download JSON) with a key file you keep outside
Git. Nothing is uploaded; both files stay on your machine.

    uv run python scripts/evaluate.py --report ~/private/report.json --key ~/private/key.json

Key format (all fields optional): missing_documents, observed_annualised_mrr, claimed_arr, founder_pct_as_entered,
cap_total_pct, runway_months, expected_rules, expected_critical_rules, expected_gate, expected_disposition.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, NamedTuple

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]

VARIANTS = ["adverse", "positive", "pdf-adverse", "pdf-positive"]
FIGURES = {  # key field -> (path in the report summary, tolerance)
    "observed_annualised_mrr": (("annualised_mrr", "amount"), Decimal("0.5")),
    "claimed_arr": (("claimed_arr", "amount"), Decimal("0.5")),
    "founder_pct_as_entered": (("founder_pct_as_entered",), Decimal("0.01")),
    "cap_total_pct": (("cap_total_pct",), Decimal("0.01")),
    "runway_months": (("runway_months",), Decimal("0.05")),
}


class Check(NamedTuple):
    name: str
    expected: str
    actual: str
    ok: bool


def _decimal(value: Any) -> Decimal | None:
    try:
        return Decimal(str(value)) if value not in (None, "") else None
    except InvalidOperation:
        return None


def _dig(tree: Any, path: tuple[str, ...]) -> Any:
    for step in path:
        tree = tree.get(step) if isinstance(tree, dict) else None
    return tree


def _gate_rules(report: dict[str, Any]) -> list[dict[str, Any]]:
    return (report.get("gate_detail") or {}).get("rules", [])


def _fired_rules(report: dict[str, Any]) -> set[str]:
    return {rule["rule_id"] for rule in _gate_rules(report) if rule.get("verified", True)}


def compare(report: dict[str, Any], key: dict[str, Any]) -> list[Check]:
    """One check per field of the key, and one per rule that fired or should have."""
    checks: list[Check] = []

    def same(name: str, expected: str, actual: str) -> None:
        checks.append(Check(name, expected, actual, expected == actual))

    if "expected_gate" in key:
        same("gate", key["expected_gate"], str(report.get("gate")))
    if "expected_disposition" in key:
        same("disposition", key["expected_disposition"], report.get("disposition", "PENDING"))
    if "missing_documents" in key:
        missing = report.get("inventory", {}).get("missing", [])
        same("missing documents", ",".join(sorted(key["missing_documents"])) or "-", ",".join(sorted(missing)) or "-")
    for name, (path, tolerance) in FIGURES.items():
        if name in key:
            expected, actual = _decimal(key[name]), _decimal(_dig(report.get("summary"), path))
            ok = expected is not None and actual is not None and abs(expected - actual) <= tolerance
            checks.append(Check(name, str(expected), "unknown" if actual is None else str(actual), ok))
    if "expected_rules" in key:
        expected_rules, fired = set(key["expected_rules"]), _fired_rules(report)
        for rule in sorted(expected_rules | fired):
            same(
                f"rule {rule}",
                "fires" if rule in expected_rules else "absent",
                "fires" if rule in fired else "absent",
            )
    return checks


def metrics(report: dict[str, Any], key: dict[str, Any], checks: list[Check]) -> dict[str, Any]:
    """Aggregate measures: field accuracy, citation resolution, critical recall, false passes."""
    fields = [c for c in checks if not c.name.startswith("rule ")]
    evidence = report.get("evidence") or {}
    cited = [eid for finding in report.get("findings", []) for eid in finding.get("evidence", [])]
    blocking = {rule["rule_id"] for rule in _gate_rules(report) if rule.get("blocking")}
    critical = set(key.get("expected_critical_rules", [])) or (set(key.get("expected_rules", [])) & blocking)
    return {
        "fields_correct": sum(c.ok for c in fields),
        "fields_total": len(fields),
        "citations_resolved": sum(eid in evidence for eid in cited),
        "citations_total": len(cited),
        "critical_found": len(critical & _fired_rules(report)),
        "critical_total": len(critical),
        "false_pass": int(report.get("gate") == "PASS" and key.get("expected_gate") not in (None, "PASS")),
        "mock": bool(report.get("mock")),
    }


def print_result(title: str, checks: list[Check], m: dict[str, Any]) -> int:
    """Print one run's checks and return how many things are wrong with it."""
    bad = sum(not c.ok for c in checks)
    print(f"\n== {title}: {len(checks) - bad}/{len(checks)} checks match")
    width = max((len(c.name) for c in checks), default=0)
    for c in checks:
        print(f"  {'ok ' if c.ok else 'XX '} {c.name:<{width}}  expected={c.expected:<22} actual={c.actual}")
    print(
        f"  fields {m['fields_correct']}/{m['fields_total']} | citations resolved {m['citations_resolved']}/"
        f"{m['citations_total']} | critical risks found {m['critical_found']}/{m['critical_total']} | "
        f"false pass {m['false_pass']} | {'MOCK (fake model)' if m['mock'] else 'LIVE model'}"
    )
    return bad + m["false_pass"] + (m["citations_total"] - m["citations_resolved"])


def _share(part: int, whole: int) -> str:
    return f"{part}/{whole} ({100 * part / whole:.1f}%)" if whole else "n/a"


def _print_totals(runs: list[dict[str, Any]]) -> None:
    total = {name: sum(m[name] for m in runs) for name in runs[0]}
    print("\n== totals")
    print(f"  field accuracy        {_share(total['fields_correct'], total['fields_total'])}")
    print(f"  citation resolution   {_share(total['citations_resolved'], total['citations_total'])}")
    print(f"  critical-risk recall  {_share(total['critical_found'], total['critical_total'])}")
    print(f"  false passes          {total['false_pass']} of {len(runs)} runs")
    print("  model                 MOCK (fake model) - not live evidence")


def run_synthetic(seeds: list[int], variants: list[str]) -> int:
    from tests.helpers import USER, client, make_runtime, run_case

    from scripts.live_app import build_room

    failures = 0
    runs: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        c = client(make_runtime(Path(tmp)))
        for seed in seeds:
            for variant in variants:
                files, key = build_room(variant, seed)
                case_id, detail = run_case(c, files, name=f"{variant}-{seed}")
                url = f"/cases/{case_id}/runs/{detail['run']['run_id']}/report"
                report = c.get(url, headers=USER).json()
                checks = compare(report, key)
                runs.append(metrics(report, key, checks))
                failures += print_result(f"{variant} seed {seed}", checks, runs[-1])
    _print_totals(runs)
    return failures


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--variants", nargs="+", default=VARIANTS, choices=VARIANTS)
    ap.add_argument("--report", type=Path, help="exported report JSON (owner mode)")
    ap.add_argument("--key", type=Path, help="labelled key JSON kept outside Git (owner mode)")
    a = ap.parse_args()
    if bool(a.report) != bool(a.key):
        ap.error("--report and --key are used together")
    if a.report:
        report, key = (json.loads(path.read_text(encoding="utf-8")) for path in (a.report, a.key))
        checks = compare(report, key)
        failures = print_result(f"report {a.report.name}", checks, metrics(report, key, checks))
    else:
        failures = run_synthetic(a.seeds, a.variants)
    print(f"\n{'PASS' if failures == 0 else f'FAIL ({failures} mismatches)'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
