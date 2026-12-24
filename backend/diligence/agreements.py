"""Read agreements: who they are with, who signed them and whether they bind."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from diligence.config_loader import Coverage
from diligence.corpus import Corpus, CorpusDoc, Passage, classify_role
from diligence.parsing import Page, normalise

_SIGNED_FOR = r"(?:signed for(?: and on behalf of)?|signed by|executed by|for and on behalf of)\b"
_SIGNATORY = re.compile(rf"\b{_SIGNED_FOR}", re.I)
_SIGNATURE = re.compile(r"signature\s*:?\s*(.*?)(?=\bsignature\s*:|$)", re.I)
_SIGNATURE_WITHIN_LINES = 5
_BLANK = re.compile(r"[\s_.\-]*")
_PARTIES = re.compile(r"between\s+(?P<a>.+?)\s*\((?P<ra>[^)]+)\)\s+and\s+(?P<b>.+?)\s*\((?P<rb>[^)]+)\)", re.I | re.S)
_CUSTOMER = re.compile(r"customer|client|purchaser|buyer", re.I)
_COMPANY = r"(?P<name>[A-Z][\w&'.\- ]+?\b(?:Pty Ltd|Ltd|Limited|Inc|LLC|plc|GmbH))\b"
_NUMBERED_PARTY = re.compile(rf"^\(?\d\)\s*{_COMPANY}", re.M)
_ADDRESSEE = re.compile(rf"^To:\s*{_COMPANY}", re.M)
_LEGAL_SUFFIX = re.compile(r"\b(pty\.?|ltd\.?|limited|inc\.?|llc|plc|co\.?)\b", re.I)
_INSTRUMENT_TITLE = re.compile(r"\bsafe\b|convertible|simple agreement for future equity|warrant|option deed")
_LETTER_TITLE = re.compile(
    r"letter of intent|\bloi\b|memorandum of understanding|\bmou\b|heads of agreement|term sheet"
)
_INSTRUMENT_OPENING = re.compile(r"simple agreement for future equity|convertible note")
_LETTER_OPENING = re.compile(r"letter of intent|memorandum of understanding")
_OPENING_CHARS = 400
_TITLE_DASH = re.compile(r"\s[-–—]\s")


def org_key(name: str) -> str:
    """A company name without its legal suffix, for comparing names printed in full."""
    return re.sub(r"\s+", " ", _LEGAL_SUFFIX.sub("", name)).strip(" ,.").casefold()


def names_organisation(title: str, name: str, scanners: dict[str, list[str]]) -> bool:
    """Whether a listed title, such as "Contract A — Acme Services Agreement", refers to "Acme Australia Pty Ltd".

    Words that many companies share (countries, "group", "holdings") never decide it. The title may shorten the name
    but not contradict it."""
    generic, wording = set(scanners["generic_organisation_words"]), set(scanners["agreement_words"])

    def distinctive(text: str) -> list[str]:
        words = re.findall(r"[^\W_]+", normalise(text))
        return [w for w in words if len(w) > 1 and not w.isdigit() and w not in generic]

    listed, full = distinctive(title), distinctive(name)
    if wording.issuperset(full):
        return False
    if any(listed[i : i + len(full)] == full for i in range(len(listed))):
        return True
    short = [w for w in listed if w not in wording]
    return bool(short) and full[: len(short)] == short


def missing_agreements(corpus: Corpus, coverage: Coverage) -> list[dict[str, Any]]:
    """Inventory entries for agreements that were listed but not supplied."""
    return [
        m
        for m in corpus.missing
        if classify_role(m["title"], coverage) == "AGREEMENT" and agreement_kind(m["title"]) != "INSTRUMENT"
    ]


@dataclass(frozen=True)
class SignatureBlock:
    signed: bool
    passage: Passage


@dataclass
class Agreement:
    doc: CorpusDoc
    kind: str  # CONTRACT | LOI | INSTRUMENT
    counterparty: str | None = None
    party_line: Passage | None = None
    blocks: list[SignatureBlock] = field(default_factory=list)
    executed_label: Passage | None = None
    non_binding: Passage | None = None

    @property
    def binding(self) -> bool:
        return self.non_binding is None

    @property
    def executed(self) -> bool | None:
        """None when no execution block was found, which proves nothing either way."""
        if not self.blocks:
            return None
        return len(self.blocks) >= 2 and all(b.signed for b in self.blocks)


def agreement_kind(title: str, opening: str = "") -> str:
    title, opening = normalise(title), normalise(opening)
    if _INSTRUMENT_TITLE.search(title) or _INSTRUMENT_OPENING.search(opening):
        return "INSTRUMENT"
    if _LETTER_TITLE.search(title) or _LETTER_OPENING.search(opening):
        return "LOI"
    return "CONTRACT"


def analyse_agreements(corpus: Corpus, coverage: Coverage) -> list[Agreement]:
    return [
        _analyse(corpus, d, coverage.risk_scanners) for d in corpus.docs if d.role == "AGREEMENT" and d.kind == "pdf"
    ]


def _analyse(corpus: Corpus, d: CorpusDoc, scanners: dict[str, list[str]]) -> Agreement:
    pages = d.parsed.pages
    agreement = Agreement(d, agreement_kind(d.title, pages[0].text[:_OPENING_CHARS] if pages else ""))
    agreement.counterparty, agreement.party_line = _counterparty(corpus, d)
    lines = list(d.passages())
    agreement.blocks = _signature_blocks(lines)
    labels = tuple(scanners["executed_label"])
    agreement.executed_label = next((p for p in lines if normalise(p.text).startswith(labels)), None)
    agreement.non_binding = _find_phrase(d, scanners["non_binding"])
    return agreement


def _find_phrase(d: CorpusDoc, phrases: list[str]) -> Passage | None:
    """The line that contains one of the phrases, or the phrase alone if it wraps over two lines."""
    for page in d.parsed.pages:
        text = normalise(page.text)
        if phrase := next((k for k in phrases if k in text), None):
            line = next((ln.text for ln in page.lines if phrase in normalise(ln.text)), phrase)
            return Passage(d, line.strip(), page=page.number)
    return None


def _signature_blocks(lines: list[Passage]) -> list[SignatureBlock]:
    """Execution blocks, one party per line or several side by side. A heading only counts when a signature line
    follows it, so prose such as "executed by both parties" is not a block."""
    blocks: list[SignatureBlock] = []
    for i, heading in enumerate(lines):
        if not _SIGNATORY.match(heading.text):
            continue
        for line in lines[i + 1 : i + 1 + _SIGNATURE_WITHIN_LINES]:
            if line.page != heading.page or _SIGNATORY.match(line.text):
                break
            if line.text.lower().startswith("signature"):
                marks = [m[1] for m in _SIGNATURE.finditer(line.text)]
                for n in range(len(_SIGNATORY.findall(heading.text))):
                    signed = n < len(marks) and not _BLANK.fullmatch(marks[n])
                    blocks.append(SignatureBlock(signed, line))
                break
    return blocks


def _counterparty(corpus: Corpus, d: CorpusDoc) -> tuple[str | None, Passage | None]:
    name, line = _customer_in_recital(d)
    if name is None:
        name, line = _other_party(corpus, d, _NUMBERED_PARTY) or _other_party(corpus, d, _ADDRESSEE) or (None, line)
    if name is None and _TITLE_DASH.search(d.title):
        name = _TITLE_DASH.split(d.title, 1)[1].strip()
    return name, line


def _customer_in_recital(d: CorpusDoc) -> tuple[str | None, Passage | None]:
    """From "between X (Supplier) and Y (Customer)"."""
    for page in d.parsed.pages:
        if m := _PARTIES.search(page.text):
            name = next((m[party] for party, role in (("a", "ra"), ("b", "rb")) if _CUSTOMER.search(m[role])), None)
            return name and " ".join(name.split()), _lines_around(d, page, m.start(), m.start())
    return None, None


def _other_party(corpus: Corpus, d: CorpusDoc, pattern: re.Pattern[str]) -> tuple[str, Passage] | None:
    """The party that is not the data room's own company: the one fewest documents name."""
    texts = [normalise(" ".join(p.text for p in x.parsed.pages)) for x in corpus.docs if x.kind == "pdf"]
    named = [
        (m["name"].strip(), _lines_around(d, page, m.start(), m.end()))
        for page in d.parsed.pages
        for m in pattern.finditer(page.text)
    ]
    return min(named, key=lambda x: (sum(normalise(x[0]) in t for t in texts), x[0]), default=None)


def _lines_around(d: CorpusDoc, page: Page, start: int, end: int) -> Passage:
    first, last = page.text.rfind("\n", 0, start) + 1, page.text.find("\n", end)
    return Passage(d, page.text[first : last if last >= 0 else None].strip(), page=page.number)


def signed_labels(corpus: Corpus) -> dict[str, Passage]:
    """Customers that management's own summary tables (pipe-delimited lines) describe as signed."""
    labels: dict[str, Passage] = {}
    for d in corpus.docs:
        if d.role == "MANAGEMENT_SUMMARY" and d.kind == "pdf":
            for line in d.passages():
                customer, *rest = line.text.split("|")
                is_header = re.search(r"\bstatus\b", line.text, re.I)
                if len(rest) >= 2 and re.search(r"\b(?:signed|executed)\b", " ".join(rest), re.I) and not is_header:
                    labels[org_key(customer)] = line
    return labels
