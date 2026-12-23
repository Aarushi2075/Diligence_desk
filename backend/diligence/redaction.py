"""Personal-information masking applied before any model call.

People are found from structured cues (signature blocks, "Name:" fields, attendance lists, person columns) and each
gets one pseudonym (PERSON_1, ...) for the whole case; a surname alone maps to the same pseudonym. E-mails, phones,
street addresses and personal identifiers are masked by pattern. A name in an honorific or signature that is not in the
dictionary is withheld and reported for human review. Roles, organisations, money, dates and percentages stay.

`MaskedText` maps masked offsets back to the source, so a citation over masked text resolves to the original span.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from dataclasses import dataclass, field

REDACTOR_VERSION = "redactor-1.1"

_ORG_WORDS = re.compile(
    r"\b(pty|ltd|limited|inc|llc|plc|fund|ventures|capital|nominees|syndicate|trust|reserve|pool|bank|"
    r"partners|holdings|group|labs|systems|analytics|health|retail|energy|foods|civil|water|ports|"
    r"logistics|robotics|data|grid|ledger|tiles|freight|ai|company|board|council|government|office|"
    r"opportunity|total|employee|option|investors?|shareholders?)\b",
    re.I,
)
_NAME = r"[A-Z][a-z'’\-]+(?:[ \t]+(?:[A-Z]\.|[A-Z][a-z'’\-]+)){1,2}"
_FULL_NAME = r"[A-Z][a-z'’\-]+[ \t]+(?:[A-Z]\.[ \t]+)?[A-Z][a-z'’\-]+"
_INITIAL_NAME = re.compile(r"(?<![\w.])[A-Z]\.[ \t]?[A-Z][a-z'’\-]+(?![\w])")
_JOB = (
    r"(?:Co-?[ \t]?[Ff]ounder|Founder|CEO|CTO|CFO|COO|Chair(?:man|woman|person)?|Managing Director|Director|"
    r"Company [Ss]ecretary|Secretary|Engineer|Developer|Designer|Contractor|Consultant|Employee|Ordinary)"
)
_SIGNATURE = re.compile(rf"Signature:[ \t]*/s/[ \t]*({_NAME})")
_NAME_CUES = [  # people are numbered in the order these find them
    re.compile(rf"(?m)^[ \t]*Name:[ \t]*({_NAME})[ \t]*$"),
    _SIGNATURE,
    re.compile(rf"(?:Prepared|Signed|Approved|Reviewed)[ \t]+by[ \t]+({_NAME})"),
    re.compile(rf"(?:Present|Attendees|Apologies):[ \t]*((?:{_NAME})(?:[ \t]*,[ \t]*{_NAME})*)"),
    re.compile(rf"(?:Director|Secretary|Witness)[ \t]*:[ \t]*({_NAME})"),
    re.compile(rf"({_FULL_NAME})[ \t]*(?:[—–\-,|(/][ \t]*)?{_JOB}\b"),  # "Jo Bloggs - Co-founder", "Jo Bloggs Director"
    re.compile(rf"Name:[ \t]*({_FULL_NAME})"),  # signature blocks printed side by side
]
_ATTENDANCE = re.compile(r"(?m)^[ \t]*(?:Present|Attendees|Apologies|In attendance):[ \t]*([^\n]+)")
_NOT_A_NAME = re.compile(
    r"\b(managing|executive|company|lead|senior|junior|chief|head|general|deputy|independent|board|founders?|director|"
    r"secretary|engineer|developer|designer|contractor|consultant|former|the|our|software|product|project|full|"
    r"present|chair|name|title|role|preference|ordinary|services|agreement)\b",
    re.I,
)
# A surname that opens an organisation's name ("Bloggs Holdings Ltd") is the organisation, which is not masked.
_ORG_TAIL = (
    r"(?![ \t]+(?:[A-Z&][\w&]*[ \t]+){0,2}(?:Pty|Ltd|Limited|Inc|LLC|Plc|PLC|Holdings|Group|Global|Ventures|Capital|"
    r"Partners|Trust)\b)"
)
_PERSON_COLUMNS = re.compile(
    r"^(member|party|person name|name|holder|shareholder|subject|employee|contractor|director|person|investor)$", re.I
)
_HONORIFIC = re.compile(r"\b(?:Mr|Mrs|Ms|Miss|Mx|Dr|Prof)\.?[ \t]+([A-Z][a-z'’\-]+(?:[ \t]+[A-Z][a-z'’\-]+)?)")

_WITHHELD = "[WITHHELD]"
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?<![\w$.,])(?:\+\d{1,3}[ \t-]?)?\(?0?\d{1,4}\)?(?:[ \t-]?\d{2,4}){2,4}(?![\w,.]\d)")
_STREET = re.compile(
    r"\b\d{1,5}[A-Za-z]?[ \t]+(?:[A-Z][a-z]+[ \t]+){1,3}(?:Street|St|Road|Rd|Avenue|Ave|Lane|Ln|Parade|Pde|Drive|Dr|"
    r"Court|Ct|Place|Pl|Terrace|Tce|Boulevard|Blvd|Highway|Hwy|Way|Crescent|Cres)\b"
    r"(?:,?[ \t]+[A-Z][a-z]+(?:[ \t]+[A-Z][a-z]+)*)?(?:[ \t]+(?:NSW|VIC|QLD|SA|WA|TAS|NT|ACT))?(?:[ \t]+\d{4})?"
)
_IDENT = re.compile(
    r"\b(?:TFN|tax file number|passport(?: no\.?| number)?|driver'?s licen[cs]e(?: no\.?)?|"
    r"medicare(?: no\.?)?|DOB|date of birth)\s*[:#]?\s*[A-Z0-9][A-Z0-9 /-]{4,}",
    re.I,
)


def _looks_like_phone(text: str) -> bool:
    digits = re.sub(r"\D", "", text)
    phone_shaped = bool(re.search(r"[\s()-]", text.strip())) or text.startswith(("+", "0"))
    starts_with_date = re.fullmatch(r"(19|20)\d{2}(0[1-9]|1[0-2])\d*", digits)
    return 9 <= len(digits) <= 13 and phone_shaped and not starts_with_date


def _looks_like_person(text: str) -> bool:
    return bool(re.fullmatch(_NAME, text)) and not _ORG_WORDS.search(text) and not _NOT_A_NAME.search(text)


@dataclass
class EntityDictionary:
    people: dict[str, str] = field(default_factory=dict)  # original full name -> pseudonym
    surnames: dict[str, str] = field(default_factory=dict)  # surname -> pseudonym

    def add(self, name: str) -> None:
        name = name.strip()
        if not _looks_like_person(name):
            return
        name = re.sub(r"\s+", " ", name)
        if name in self.people:
            return
        pseudonym = f"PERSON_{len(self.people) + 1}"
        self.people[name] = pseudonym
        surname = name.split()[-1]
        if len(surname) >= 3:
            # A surname shared by several people is masked but not attributed to one of them.
            self.surnames[surname] = "PERSON_SURNAME" if surname in self.surnames else pseudonym

    def add_initialled(self, name: str) -> None:
        """'J. Bloggs': the same person as a known 'Jo Bloggs', otherwise a new one. The bare surname is not
        added, because 'A. Fees' could be a lettered heading."""
        if name in self.people:
            return
        initial, surname = name[0], re.split(r"[. \t]+", name)[-1]
        same = {p for n, p in self.people.items() if n[0] == initial and n.split()[-1] == surname}
        self.people[name] = same.pop() if len(same) == 1 else f"PERSON_{len(set(self.people.values())) + 1}"

    def mapping(self) -> dict[str, str]:
        """Pseudonym -> the first name recorded for it."""
        out: dict[str, str] = {}
        for name, pseudonym in self.people.items():
            out.setdefault(pseudonym, name)
        return out


def build_dictionary(texts: list[str], tables: list[tuple[list[str], list[list[str]]]]) -> EntityDictionary:
    """Collect people from page or line `texts` and from `tables`, given as (header, rows) pairs."""
    people = EntityDictionary()
    for text in texts:
        for cue in _NAME_CUES:
            for match in cue.finditer(text):
                for name in re.split(r"\s*,\s*", match.group(1)):
                    people.add(name)
        for match in _ATTENDANCE.finditer(text):
            for name in re.findall(_FULL_NAME, re.sub(r"\([^)]*\)", "", match.group(1))):
                people.add(name)
        for line in text.splitlines():  # pipe tables inside PDFs: the first column is often a person
            if "|" in line:
                people.add(line.split("|")[0])
    for header, rows in tables:
        columns = [i for i, title in enumerate(header) if _PERSON_COLUMNS.match(title.strip())]
        for row in rows:
            for i in columns:
                if i < len(row):
                    people.add(re.sub(r"\s*\([^)]*\)", "", row[i]))
    # Initials last, so they can be matched to the full names.
    for text in [*texts, *("\n".join(" ".join(row) for row in rows) for _, rows in tables)]:
        for match in _INITIAL_NAME.finditer(text):
            people.add_initialled(match.group(0))
    return people


@dataclass
class MaskedText:
    text: str
    spans: list[tuple[int, int, int, int]]  # sorted replacements: masked start and end, original start and end
    uncertain: list[tuple[int, int]]  # original offsets of withheld spans

    def _replacement_at(self, offset: int) -> tuple[int, int, int, int] | None:
        """The last replacement that starts at or before a masked offset."""
        i = bisect_right(self.spans, offset, key=lambda span: span[0]) - 1
        return self.spans[i] if i >= 0 else None

    def to_original(self, offset: int) -> int:
        """Map a masked offset to the source. An offset inside a replacement maps to the start of what it replaced."""
        span = self._replacement_at(offset)
        if span is None:
            return offset
        _, masked_end, original_start, original_end = span
        return original_start if offset < masked_end else original_end + (offset - masked_end)

    def original_span(self, start: int, end: int) -> tuple[int, int]:
        """Map a masked range to the source, taking in the whole of any replacement it ends inside."""
        last = max(end - 1, start)
        span = self._replacement_at(last)
        if span and last < span[1]:
            return self.to_original(start), span[3]
        return self.to_original(start), self.to_original(end)


class Masker:
    def __init__(self, dictionary: EntityDictionary) -> None:
        self.d = dictionary
        self._pattern_pseudonyms: dict[tuple[str, str], str] = {}  # (kind, original text) -> pseudonym
        names = sorted(dictionary.people, key=len, reverse=True)
        surnames = sorted(dictionary.surnames, key=len, reverse=True)
        alternatives = [re.escape(n) for n in names] + [re.escape(s) + _ORG_TAIL for s in surnames]
        self._names = re.compile(r"\b(" + "|".join(alternatives) + r")(?!\w)") if alternatives else None

    def _pseudonym(self, kind: str, original: str) -> str:
        key = (kind, original.lower())
        if key not in self._pattern_pseudonyms:
            number = sum(k == kind for k, _ in self._pattern_pseudonyms) + 1
            self._pattern_pseudonyms[key] = f"{kind}_{number}"
        return self._pattern_pseudonyms[key]

    def mapping(self) -> dict[str, str]:
        """Pseudonym -> original text. Stored for the audit trail and never sent to the model."""
        patterns = {pseudonym: original for (_, original), pseudonym in self._pattern_pseudonyms.items()}
        return {**self.d.mapping(), **patterns}

    def mask(self, text: str) -> MaskedText:
        found: list[tuple[int, int, str]] = []  # start, end, replacement

        def replace(span: tuple[int, int], replacement: str) -> None:
            start, end = span
            if all(end <= s or start >= e for s, e, _ in found):  # the first pattern to claim a span keeps it
                found.append((start, end, replacement))

        for kind, pattern in (("EMAIL", _EMAIL), ("IDENTIFIER", _IDENT), ("ADDRESS", _STREET), ("PHONE", _PHONE)):
            for match in pattern.finditer(text):
                if kind != "PHONE" or _looks_like_phone(match.group(0)):
                    replace(match.span(), self._pseudonym(kind, match.group(0)))
        people, surnames = self.d.people, self.d.surnames
        if self._names:
            for match in self._names.finditer(text):
                name = match.group(1)
                replace(match.span(), people.get(name) or surnames[name])
        for match in _HONORIFIC.finditer(text):
            name = match.group(1)
            if name not in people and name.split()[-1] not in surnames:
                replace(match.span(1), _WITHHELD)
        for match in _SIGNATURE.finditer(text):
            if match.group(1) not in people:
                replace(match.span(1), _WITHHELD)

        parts: list[str] = []
        spans: list[tuple[int, int, int, int]] = []
        position = masked_position = 0
        for start, end, replacement in sorted(found):
            masked_start = masked_position + start - position
            masked_position = masked_start + len(replacement)
            parts += [text[position:start], replacement]
            spans.append((masked_start, masked_position, start, end))
            position = end
        parts.append(text[position:])
        uncertain = [(start, end) for start, end, replacement in sorted(found) if replacement == _WITHHELD]
        return MaskedText("".join(parts), spans, uncertain)

    def mask_str(self, text: str) -> str:
        return self.mask(text).text
