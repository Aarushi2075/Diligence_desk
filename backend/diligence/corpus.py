"""One run's documents: classified and masked.

References such as DOC03 resolve only within the run. The model sees masked text and titles.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any

from diligence.config_loader import Coverage
from diligence.parsing import ParsedDocument, normalise
from diligence.redaction import MaskedText, Masker, build_dictionary

_INVENTORY_LINE = re.compile(r"^\s*(\d{1,3})\s*[.)\-–:|]?\s+(.{3,}?)\s*(?:\((\d+)\s*pages?\))?\s*$", re.I)
_PAGES_COLUMN = re.compile(r"\bpages?\b|\bpp\b", re.I)
_GAP = r"[\s|,;\-–—]+"
_FORMAT = r"(?:PDF|CSV|XLSX?|DOCX?)"
_TITLE_PAGES = re.compile(rf"^(?P<title>.{{3,}}?){_GAP}(?:{_FORMAT}{_GAP})?(?P<n>\d{{1,3}})\s*(?:pages?|pp?\.?)$", re.I)
_TITLE_FORMAT = re.compile(rf"^(?P<title>.{{3,}}?){_GAP}{_FORMAT}(?:{_GAP}(?:(?P<n>\d{{1,3}})|n/?a))?$", re.I)
_TITLE_EDGES = " .|-–—"
_NO_WORDS = re.compile(r"[\d\s.,%$A-Z]+")
_FILENAME_NUMBER = re.compile(r"^\s*\d{1,3}\s*[-_.)]*\s*")


def classify_role(title: str, coverage: Coverage) -> str:
    """The role with the longest keyword found in the title."""
    text = normalise(title)
    found = [(len(k), role) for role, spec in coverage.document_roles.items() for k in spec.keywords if k in text]
    return max(found, key=lambda x: x[0])[1] if found else "OTHER"


def _is_limited(title: str, parsed: ParsedDocument, role: str, coverage: Coverage) -> bool:
    """The title calls it a draft, unsigned or unaudited, or an independent document says so about itself: in its
    heading lines, or in a phrase that documents of its role use. Mentions of other documents don't count."""
    words = coverage.limited_corroboration_keywords
    if any(w in normalise(title) for w in words):
        return True
    if not coverage.document_roles[role].independent:
        return False
    if parsed.kind == "pdf":
        lines = [ln.text for p in parsed.pages for ln in p.lines]
        heading = [ln.text for p in parsed.pages[:1] for ln in p.lines[:5]]
    else:
        lines = heading = [r.raw for r in parsed.rows if r.kind in ("title", "note")]
    label = re.compile(rf"\b(?:{'|'.join(map(re.escape, words))})\b")
    text = normalise(" ".join(lines))  # sentences wrap over lines
    return any(label.search(normalise(ln)) for ln in heading) or any(
        phrase in text for phrase in coverage.limited_text_phrases.get(role, [])
    )


def extract_inventory(parsed: ParsedDocument, self_doc_id: str | None) -> list[dict[str, Any]]:
    """The numbered documents an index lists, with the page counts it states."""
    if parsed.kind == "pdf":
        lines = [ln.text for p in parsed.pages for ln in p.lines]
    else:
        lines = [" ".join(filter(None, r.cells)) for r in parsed.rows if r.kind in ("data", "title", "note")]
    has_pages_column = bool(_PAGES_COLUMN.search(" ".join([*lines, *parsed.header])))
    items: dict[str, dict[str, Any]] = {}
    for line in lines:
        m = _INVENTORY_LINE.match(line)
        if not m:
            continue
        doc_id = f"{int(m[1]):02d}"
        title, pages = m[2].strip(_TITLE_EDGES), m[3]
        tail = _TITLE_PAGES.match(title) or (_TITLE_FORMAT.match(title) if has_pages_column else None)
        if tail and pages is None:  # the format and page columns were printed after the title
            title, pages = tail["title"].strip(_TITLE_EDGES), tail["n"]
        if doc_id == self_doc_id or len(title) < 3 or _NO_WORDS.fullmatch(title):
            continue
        items.setdefault(doc_id, {"doc_id": doc_id, "title": title, "expected_pages": int(pages) if pages else None})
    return [items[doc_id] for doc_id in sorted(items)]


@dataclass
class CorpusDoc:
    doc_key: str
    doc_id: str | None
    ref: str
    filename: str
    title: str
    role: str
    independent: bool
    limited: bool
    parsed: ParsedDocument
    version_id: str | None
    masked_title: str = ""
    masked_pages: dict[int, MaskedText] = field(default_factory=dict)
    masked_rows: dict[int, MaskedText] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        return self.parsed.kind

    def passages(self) -> Iterator[Passage]:
        """Every line of a PDF or row of a CSV, with its place."""
        for page in self.parsed.pages:
            for ln in page.lines:
                yield Passage(self, ln.text.strip(), page=page.number)
        for row in self.parsed.rows:
            yield Passage(self, row.raw.strip(), row=row.line)


@dataclass(frozen=True)
class Passage:
    """Original text and where it was found."""

    doc: CorpusDoc
    text: str
    page: int | None = None
    row: int | None = None


class Corpus:
    def __init__(
        self, docs: list[CorpusDoc], missing: list[dict[str, Any]], masker: Masker, inventory: list[dict[str, Any]]
    ) -> None:
        self.docs = docs
        self.by_ref = {d.ref: d for d in docs}
        self.missing = missing
        self.masker = masker
        self.inventory = inventory

    @staticmethod
    def build(
        records: list[dict[str, Any]],
        parsed: dict[str, ParsedDocument],
        coverage: Coverage,
        inventory: list[dict[str, Any]],
    ) -> Corpus:
        listed = {i["doc_id"]: i["title"] for i in inventory}
        records = sorted(records, key=lambda r: (r.get("doc_id") or "zz", r["filename"]))
        docs = []
        for record, ref in zip(records, _references(records), strict=True):
            document = parsed[record["doc_key"]]
            stem = _FILENAME_NUMBER.sub("", PurePosixPath(record["filename"]).stem).replace("_", " ")
            title = listed.get(record.get("doc_id")) or stem or document.title
            role = classify_role(f"{title} {stem}", coverage)
            docs.append(
                CorpusDoc(
                    doc_key=record["doc_key"],
                    doc_id=record.get("doc_id"),
                    ref=ref,
                    filename=record["filename"],
                    title=title,
                    role=role,
                    independent=coverage.document_roles[role].independent,
                    limited=_is_limited(title, document, role, coverage),
                    parsed=document,
                    version_id=record.get("version_id"),
                )
            )
        masker = _build_masker(docs)
        for d in docs:
            d.masked_title = masker.mask_str(d.title)
            d.masked_pages = {p.number: masker.mask(p.text) for p in d.parsed.pages}
            d.masked_rows = {r.line: masker.mask(r.raw) for r in d.parsed.rows}
        supplied = {d.doc_id for d in docs}
        return Corpus(docs, [i for i in inventory if i["doc_id"] not in supplied], masker, inventory)

    def find_special(self, which: str, coverage: Coverage) -> list[CorpusDoc]:
        """Documents that serve as the inventory or the claims: by title, else by their usual number."""
        spec = coverage.special_documents[which]
        found = [d for d in self.docs if any(k in normalise(d.title) for k in spec.title_keywords)]
        if which == "claims":  # "Claims register" could be evidence, so prefer a document that only asserts
            found = [d for d in found if d.role in ("ASSERTION", "OTHER")] or found
        return found or [d for d in self.docs if d.doc_id in spec.doc_ids]

    def uncertain_spans(self) -> list[dict[str, Any]]:
        """Text withheld from the model because it may name a person the dictionary doesn't know."""
        return [
            {"ref": d.ref, where: number, "start": start, "end": end}
            for d in self.docs
            for where, texts in (("page", d.masked_pages), ("row", d.masked_rows))
            for number, masked in texts.items()
            for start, end in masked.uncertain
        ]

    def manifest_for_model(self) -> list[dict[str, Any]]:
        supplied = [
            {
                "doc": d.ref,
                "title": d.masked_title,
                "role": d.role,
                "kind": d.kind,
                "limited_corroboration": d.limited,
                **({"pages": d.parsed.page_count} if d.kind == "pdf" else {"rows": len(d.parsed.rows)}),
            }
            for d in self.docs
        ]
        missing = [
            {"doc": f"DOC{m['doc_id']}", "title": self.masker.mask_str(m["title"]), "status": "MISSING"}
            for m in self.missing
        ]
        return supplied + missing


def _references(records: list[dict[str, Any]]) -> Iterator[str]:
    """DOC03 by document number, DOC03a and DOC03b when files share one, DOCX1 when a file has none."""
    doc_ids = [r.get("doc_id") or None for r in records]
    copies = Counter(doc_ids)
    seen: Counter[str | None] = Counter()
    for doc_id in doc_ids:
        seen[doc_id] += 1
        if not doc_id:
            yield f"DOCX{seen[doc_id]}"
        else:
            yield f"DOC{doc_id}" + (chr(ord("a") + seen[doc_id] - 1) if copies[doc_id] > 1 else "")


def _build_masker(docs: list[CorpusDoc]) -> Masker:
    texts = [page.text for d in docs for page in d.parsed.pages] + [d.filename for d in docs]
    tables = [(d.parsed.header, [r.cells for r in d.parsed.rows if r.kind == "data"]) for d in docs if d.kind == "csv"]
    return Masker(build_dictionary(texts, tables))
