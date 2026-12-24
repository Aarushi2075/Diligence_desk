"""Read the registers of owners and contributors."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass

from diligence.config_loader import Coverage
from diligence.corpus import Corpus, CorpusDoc, Passage
from diligence.extractors import Holding, cell, column, holdings
from diligence.parsing import normalise


def ownership_register(corpus: Corpus) -> list[tuple[Holding, Passage]]:
    """Holders with a percentage, and any declared capital with a share count."""
    return [
        (h, Passage(d, h.row.raw.strip(), row=h.row.line))
        for d in corpus.docs
        if d.role == "REGISTER"
        for h in holdings(d.parsed.rows)
        if (h.shares if h.declared else h.pct) is not None and (h.declared or h.row.kind == "data")
    ]


def founders(corpus: Corpus, coverage: Coverage) -> set[str]:
    """Known people that any document names beside the word founder."""
    words = coverage.risk_scanners["founder_role"]
    lines = [p.text for d in corpus.docs for p in d.passages() if any(w in p.text.lower() for w in words)]
    return {name for name in corpus.masker.d.people if any(name in line for line in lines)}


@dataclass(frozen=True)
class IpStatement:
    """What a register row or a sentence says about one contributor's rights to their work."""

    passage: Passage
    gap: bool
    prior_employer: bool
    material: bool
    names: frozenset[str]  # pseudonyms
    roles: frozenset[str]


_IP = r"(?:\bIP\b|intellectual[- ]property)"
_NO_IP_ASSIGNMENT = re.compile(
    rf"\b(?:no|not|without|lacks?)\b[^.]{{0,60}}?(?:{_IP}[^.]{{0,20}}?\bassign\w*|\bassign\w*(?:\s+\w+){{0,2}}\s+{_IP})",
    re.I,
)
_IP_STATUS_NEGATIVE = re.compile(
    rf"{_IP}\s+(?:is\s+|has\s+been\s+|assign\w*\s+(?:is\s+|status\s+)?)*"
    r"(?:not (?:been )?(?:signed|assigned|confirmed|executed)|unsigned|unassigned|pending|missing)\b",
    re.I,
)
# "No issues with IP assignments" and "not been independently verified" don't say that one is missing.
_NOT_A_GAP = re.compile(r"\b(?:gaps?|issues?|exceptions?|concerns?|disputes?|outstanding|verified|only)\b", re.I)
_MERELY_UNVERIFIED = re.compile(r"[^.]{0,40}\bverified\b", re.I)


def ip_statements(corpus: Corpus, coverage: Coverage) -> list[IpStatement]:
    """Gaps in IP assignment and mentions of prior employers, in prose and in the rows of people registers."""
    scanners = coverage.risk_scanners
    prose = [d for d in corpus.docs if d.kind == "pdf" and d.role in ("PEOPLE", "CORPORATE")]
    tables = [d for d in corpus.docs if d.kind == "csv" and d.role == "PEOPLE"]
    return [
        *(s for d in prose for s in _statements_in_prose(corpus, d, scanners)),
        *(s for d in tables for s in _statements_in_table(corpus, d, scanners)),
    ]


def _statements_in_prose(corpus: Corpus, d: CorpusDoc, scanners: dict[str, list[str]]) -> Iterator[IpStatement]:
    """Sentences wrap, so each line is read with the next one; a match must start on the line it is cited to."""
    material = re.compile(rf"\b(?:{'|'.join(map(re.escape, scanners['ip_material_roles']))})\b", re.I)
    for page in d.parsed.pages:
        lines = [ln.text.strip() for ln in page.lines]
        for before, line, after in zip(["", *lines], lines, [*lines[1:], ""], strict=False):
            gap = _states_ip_gap(line, after)
            prior_employer = any(k in normalise(line) for k in scanners["prior_employer"])
            if gap or prior_employer:
                continues = re.match(r"[a-z]", line) and not re.search(r"[.:]$", before)
                context = f"{before} {line}" if continues else line  # the role may be named where the sentence began
                passage = Passage(d, line, page=page.number)
                yield _statement(
                    corpus, passage, context, scanners, gap, prior_employer, bool(material.search(context))
                )


def _states_ip_gap(line: str, after: str) -> bool:
    text = f"{line} {after}"
    m = _NO_IP_ASSIGNMENT.search(text) or _IP_STATUS_NEGATIVE.search(text)
    if not m or m.start() >= len(line):
        return False
    return not _NOT_A_GAP.search(m[0]) and not _MERELY_UNVERIFIED.match(text, m.end())


def _statements_in_table(corpus: Corpus, d: CorpusDoc, scanners: dict[str, list[str]]) -> Iterator[IpStatement]:
    header = d.parsed.header
    assignment = column(header, r"assign|\bip\b")
    if assignment is None:
        return
    role, notes = column(header, r"role|position|title"), column(header, r"note|comment")
    negatives = scanners["ip_not_assigned"]
    for row in d.parsed.rows:
        if row.kind != "data":
            continue
        status = normalise(cell(row, assignment))
        gap = status in negatives or status.startswith(tuple(k for k in negatives if len(k) > 3))
        prior_employer = any(k in normalise(cell(row, notes)) for k in scanners["prior_employer"])
        if gap or prior_employer:
            passage = Passage(d, row.raw.strip(), row=row.line)
            material = any(k in normalise(cell(row, role)) for k in scanners["ip_material_roles"])
            yield _statement(corpus, passage, row.raw, scanners, gap, prior_employer, material)


def _statement(
    corpus: Corpus,
    passage: Passage,
    context: str,
    scanners: dict[str, list[str]],
    gap: bool,
    prior_employer: bool,
    material: bool,
) -> IpStatement:
    names = frozenset(alias for name, alias in corpus.masker.d.people.items() if name in context)
    roles = frozenset(k for k in scanners["contributor_roles"] if re.search(rf"\b{re.escape(k)}s?\b", context, re.I))
    return IpStatement(passage, gap, prior_employer, material, names, roles)


def same_contributor(statements: list[IpStatement]) -> list[list[IpStatement]]:
    """Group statements about one person, so a gap recorded in two documents is one finding with both as evidence."""
    groups: list[list[IpStatement]] = []
    for s in sorted(statements, key=lambda s: not s.names):  # named ones first, so unnamed ones can join them
        home = next((g for g in groups if all(_about_same_person(s, other) for other in g)), None)
        if home is None:
            groups.append([s])
        else:
            home.append(s)
    return groups


def _about_same_person(a: IpStatement, b: IpStatement) -> bool:
    """A shared name settles it, and different names keep people apart. Without names, statements join when they
    describe the same kind of contributor, or repeat a point within one PDF. Two rows of a table are two people."""
    same_doc = a.passage.doc is b.passage.doc
    if same_doc and a.passage.row is not None:
        return False
    if a.names and b.names:
        return bool(a.names & b.names)
    return a.material == b.material and (same_doc or bool(a.roles & b.roles))
