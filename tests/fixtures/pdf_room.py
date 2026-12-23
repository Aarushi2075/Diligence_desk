"""A second synthetic data room whose evidence is laid out as printed PDF statements and registers.

`generate.py` keeps financials, people and MRR history in CSVs. Rooms prepared by hand often print them as tables in
PDFs, put execution blocks side by side, quote claims as speech and add a declared-capital row to the cap table.
Everything here is invented and varies by seed; nothing is derived from the private assessment files.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from decimal import Decimal

from tests.fixtures.generate import FIRST, LAST, _csv_bytes, _pdf_bytes

MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct"]
COMPANIES = ["Tidewrack Software", "Bramblegate Systems", "Copperline Analytics", "Fernhollow Labs"]
CLIENTS = ["Osprey Haulage", "Quarrytown Foods", "Larkspur Clinics", "Dunmore Tiles", "Sable Point Energy"]


@dataclass
class PdfRoom:
    files: dict[str, bytes]
    key: dict
    people: list[str] = field(default_factory=list)


def _names(rng: random.Random, n: int) -> list[str]:
    firsts, lasts = rng.sample(FIRST, n), rng.sample(LAST, n)
    return [f"{f} {last}" for f, last in zip(firsts, lasts, strict=True)]


def _short(name: str) -> str:
    return f"{name[0]}. {name.split()[1]}"


def build_pdf_room(seed: int, variant: str = "adverse") -> PdfRoom:
    bad = variant == "adverse"
    rng = random.Random(seed * 104729 + bad)
    co = f"{rng.choice(COMPANIES)} Pty Ltd"
    ceo, cto, dev, signer = _names(rng, 4)
    a, b, c = rng.sample(CLIENTS, 3)

    base = rng.randint(50, 140) * 500
    mrr = [base]
    for _ in MON[1:]:
        step = rng.choice([-1000, -500, 500, 1000]) if bad else rng.choice([500, 1000, 1500])
        mrr.append(mrr[-1] + step)
    annual = mrr[-1] * 12
    claimed_arr = (annual * rng.randint(16, 24) // 10 // 100_000 + 1) * 100_000 if bad else annual
    arr_words = f"A${Decimal(claimed_arr) / 1_000_000:.1f}M" if bad else f"A${claimed_arr:,}"
    growth = rng.choice([15, 20, 35]) if bad else 0
    burn = rng.randint(50, 110) * 1000
    cash = burn * rng.randint(2, 5) if bad else burn * rng.randint(12, 24)
    net = -rng.randint(60, 300) * 1000 if bad else rng.randint(200, 900) * 1000
    f1, f2 = (rng.randint(20, 26), rng.randint(15, 22)) if bad else (rng.randint(30, 36), rng.randint(22, 28))
    reserve, over = 10, rng.randint(4, 14) if bad else 0
    investor = 100 + over - f1 - f2 - reserve
    declared = 8_000_000
    raise_m = rng.randint(11, 39)
    safe = rng.randint(12, 40) * 10_000

    titles = {
        "01": "Investor Claims Summary",
        "02": "Revenue Report and MRR History",
        "03": "Financial Statements",
        "04": "Cap Table",
        "05": f"Master Services Agreement ({a})",
        "06": f"Reseller Agreement ({b})",
        "07": f"{'Letter of Intent' if bad else 'Services Agreement'} ({a if bad else c})",
        "08": "Fundraising Update",
        "09": "AML and KYC Counterparty File Note",
        "10": "Minutes of Directors Meeting",
        "11": "Incorporation Record",
        "12": "Personnel and IP Assignment Schedule",
    }
    if bad:
        titles["13"] = "SAFE Note Terms"  # listed, never supplied

    def page(num: str, *lines: str) -> list[str]:
        return [f"{co}   Doc {num}", titles[num], *lines]

    def signed(left: str, right: str, left_signed: bool) -> list[str]:
        blank = "______________"
        return [
            "Execution",
            f"Signed for {left} Signed for {right}",
            f"Signature: {_short(ceo) if left_signed else blank} Signature: {_short(signer)}",
            f"Name: {ceo if left_signed else '[to be completed]'} Name: {signer}",
        ]

    def parties(other: str, role: str) -> list[str]:
        return [
            "This agreement is made on 4 May 2026 between:",
            f"(1) {co} (Supplier); and",
            f"(2) {other} Pty Ltd ({role}).",
        ]

    growth_claim = f"We are growing {growth}% month-on-month." if bad else None
    claims = [
        f"We have {arr_words} ARR.",
        growth_claim,
        "We have three signed customer contracts.",
        "The founders hold a majority stake." if bad else f"The founders own {f1 + f2}% of the company.",
        f"We are raising A${raise_m / 10:.1f}M from sophisticated investors only."
        if bad
        else f"We are raising A${raise_m / 10:.1f}M from wholesale investors.",
    ]
    claim_lines: list[str] = []
    for i, text in enumerate([t for t in claims if t], start=1):
        claim_lines += [f"Claim {i} - {['One', 'Two', 'Three', 'Four', 'Five'][i - 1]}", f'"{text}"']

    months = [f"{m} {v:,}" for m, v in zip(MON, mrr, strict=True)]
    fy = 2024
    no_ip = "No - agreement has no IP assignment"
    docs: dict[str, tuple[str, list[list[str]]]] = {
        "01": ("Investor_Claims", [page("01", *claim_lines)]),
        "02": (
            "Revenue_Report",
            [
                page(
                    "02",
                    "Annual totals are in USD. Recurring revenue is billed in A$.",
                    f"FY{fy} (year ended 30 June {fy}) Total revenue US${rng.randint(300, 900) * 1000:,}",
                    "Monthly recurring revenue - 2026 (A$)",
                    "Month MRR (A$) Month MRR (A$)",
                    *(" ".join(months[i : i + 2]) for i in range(0, len(months), 2)),
                    "Subscription invoices are issued monthly.",
                )
            ],
        ),
        "03": (
            "Financial_Statements",
            [
                page(
                    "03",
                    f"Line item FY{fy} (USD) FY{fy + 1} (USD)",
                    f"Total revenue {rng.randint(300, 900) * 1000:,} {rng.randint(300, 900) * 1000:,}",
                    "Balance sheet (A$)",
                    f"Cash at bank {cash:,}",
                    f"Net assets {f'({-net:,})' if net < 0 else f'{net:,}'}",
                    "Cash flow (A$)",
                    f"Average monthly net burn ({burn:,})",
                    "These accounts are unaudited.",
                )
            ],
        ),
        "05": ("MSA", [page("05", *parties(a, "Customer"), "The initial term is 12 months."), signed(co, a, True)]),
        "06": (
            "Reseller_Agreement",
            [
                page(
                    "06",
                    *parties(b, "Reseller"),
                    "The initial term is 24 months.",
                    "Fees may be paid by a third party on notice." if bad else "Fees are payable by the Reseller.",
                ),
                signed(co, b, not bad),
            ],
        ),
        "07": (
            "Letter_of_Intent" if bad else "Services_Agreement",
            [page("07", f"To: {a} Pty Ltd", "This letter is non-binding until a contract is executed by both parties.")]
            if bad
            else [page("07", *parties(c, "Customer"), "The initial term is 12 months."), signed(co, c, True)],
        ),
        "08": (
            "Fundraising_Update",
            [
                page(
                    "08",
                    f"Target raise A${raise_m * 100_000:,}",
                    "The offer is open to all. No investor has yet been verified as a wholesale investor."
                    if bad
                    else "The offer is made only to wholesale parties whose certificates are held on file.",
                )
            ],
        ),
        "09": (
            "KYC_File_Note",
            [
                page(
                    "09",
                    f"{signer}, Director of {b}, is a politically exposed person."
                    if bad
                    else "All screening is clear.",
                    "The beneficial owner has not been identified or verified." if bad else "Owners are identified.",
                )
            ],
        ),
        "10": (
            "Directors_Minutes",
            [
                page(
                    "10",
                    f"Present: {ceo} (Chair), {cto}.",
                    f"The board approved a raise of A${raise_m * 100_000:,}.",
                    # The register records the same gap, so it must be reported once.
                    *(["It was noted that the lead developer has not signed an IP assignment."] if bad else []),
                )
            ],
        ),
        "11": (
            "Incorporation_Record",
            [
                page(
                    "11",
                    f"The company was incorporated on {'9 March 2024' if bad else '9 March 2019'}.",
                    f"{ceo} Director",
                    f"{cto} Director",
                )
            ],
        ),
        "12": (
            "Personnel_and_IP",
            [
                page(
                    "12",
                    "Person Role IP assignment",
                    f"{ceo} CEO / Founder Yes - deed signed",
                    f"{cto} CTO / Founder Yes - deed signed",
                    f"{_short(dev)} Lead developer {no_ip if bad else 'Yes - deed signed'}",
                    f"The lead developer {'has not' if bad else 'has'} signed an assignment of intellectual property.",
                    *(
                        ["The lead developer began the prototype during a previous tenure at another company."]
                        if bad
                        else []
                    ),
                )
            ],
        ),
    }
    index = []
    for n, t in titles.items():
        listed_pages = len(docs[n][1]) if n in docs else 2
        if bad and n == "09":
            listed_pages += 2  # the supplied file is shorter than the index says
        index.append(f"{n} {t} {'CSV 1' if n == '04' else f'PDF {listed_pages}'}")
    docs["00"] = ("Data_Room_Index", [["Data Room Index", "# Document Format Pages", *index]])
    pct = [(f"{ceo} (Founder)", "Ordinary", f1), (f"{cto} (Founder)", "Ordinary", f2)]
    pct += [("Longreach Seed Fund", "Preference", investor), ("Option pool", "Options", reserve)]
    listed = sum(p for *_, p in pct)
    cap = [
        [f"{co} - Capitalisation Table"],
        ["Holder", "Class", "Shares", "Fully-diluted %"],
        *([h, k, str(declared * p // 100), f"{p}%"] for h, k, p in pct),
        ["TOTAL (as entered)", "", str(declared * listed // 100), f"{listed}%"],
        ["Declared issued & reserved capital", "", str(declared), "100%"],
    ]
    rows = _csv_bytes(cap)
    if bad:  # an unquoted note, so the CSV reader splits the amount at its comma
        rows += f"Note: A US${safe:,} SAFE remains outstanding and is not reflected in the holdings above.\n".encode()
    files = {f"{n}_{stem}.pdf": _pdf_bytes(pages) for n, (stem, pages) in docs.items()}
    files["04_Cap_Table.csv"] = rows

    rules = {
        "MISSING_REQUIRED_DOCUMENT",
        "INCOMPLETE_DOCUMENT",
        "MATERIAL_ARR_GAP",
        "GROWTH_CLAIM_UNSUPPORTED",
        "CONTRADICTED_EXECUTION_COUNT",
        "INVALID_CAP_TOTAL",
        "SHARE_COUNT_MISMATCH",
        "OUTSTANDING_INSTRUMENT",
        "UNSIGNED_EXECUTION_BLOCK",
        "NON_BINDING_AGREEMENT",
        "SAME_COUNTERPARTY",
        "RUNWAY_BELOW_THRESHOLD",
        "NEGATIVE_NET_ASSETS",
        "PERIOD_BEFORE_INCORPORATION",
        "PEP_OR_UBO_INDICATOR",
        "THIRD_PARTY_PAYMENT",
        "FUNDRAISING_REVIEW",
        "MATERIAL_IP_ASSIGNMENT_GAP",
        "PRIOR_EMPLOYER_RIGHTS",
    }
    key = {
        "seed": seed,
        "variant": f"pdf-{variant}",
        "missing_documents": ["13"] if bad else [],
        "observed_annualised_mrr": str(annual),
        "claimed_arr": str(claimed_arr),
        "founder_pct_as_entered": str(f1 + f2),
        "cap_total_pct": str(listed),
        "runway_months": str((Decimal(cash) / burn).quantize(Decimal("0.01"))),
        "expected_rules": sorted(rules) if bad else [],
        "expected_critical_rules": sorted(r for r in rules if r.startswith(("MATERIAL", "INVALID_CAP", "CONTRADICTED")))
        if bad
        else [],
        "expected_gate": "FAIL" if bad else "PASS",
        "expected_disposition": "PENDING",
    }
    return PdfRoom(files, key, [ceo, cto, dev, signer, *map(_short, (ceo, cto, dev, signer))])
