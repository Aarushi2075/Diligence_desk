"""Find passages in the original documents and turn them into validated evidence."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator
from typing import Any

from diligence.citations import validate_citation
from diligence.corpus import Corpus, Passage
from diligence.parsing import normalise

MIN_PASSAGE_CHARS = 6
MAX_PASSAGES = 5  # enough to show a pattern without repeating a whole document


def cite(corpus: Corpus, passage: Passage) -> dict[str, Any] | None:
    ref = passage.doc.ref
    return validate_citation(corpus, doc_ref=ref, page=passage.page, row=passage.row, quote=passage.text).evidence


def mentions(corpus: Corpus, keywords: Collection[str], roles: Collection[str]) -> Iterator[Passage]:
    """Lines and rows, in documents of these roles, that contain any of the keywords."""
    for d in corpus.docs:
        if d.role in roles:
            for passage in d.passages():
                text = normalise(passage.text)
                if len(passage.text) >= MIN_PASSAGE_CHARS and any(k in text for k in keywords):
                    yield passage


def distinct(eids: Iterable[str], evidence: dict[str, dict[str, Any]], operands: Collection[str]) -> list[str]:
    """Drop quotes that overlap another quote of the same page or row, keeping the longest.

    Operands of a calculation always stay, so that its inputs still resolve."""
    eids = list(dict.fromkeys(eids))
    known = {e: evidence[e] for e in eids if e in evidence}
    kept: list[str] = []
    for eid in sorted(known, key=lambda e: (e not in operands, known[e]["start"] - known[e]["end"])):
        if eid in operands or not any(_overlap(known[eid], known[k]) for k in kept):
            kept.append(eid)
    return [e for e in eids if e in kept or e not in known]


def _overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    same_place = all(a[k] == b[k] for k in ("doc_key", "page", "row"))
    return same_place and a["start"] < b["end"] and b["start"] < a["end"]
