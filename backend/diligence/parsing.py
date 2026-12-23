"""Validate uploaded bytes and parse them locally into pages (PDF) or physical rows (CSV)."""

from __future__ import annotations

import csv
import hashlib
import io
import itertools
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath
from typing import Any, Literal

from common.logs import get_logger

log = get_logger(__name__)

PARSER_VERSION = "parser-1.2"  # part of the parse cache key: bump it whenever the output changes

DocKind = Literal["pdf", "csv"]
RowKind = Literal["title", "header", "data", "total", "note", "blank"]

_ARCHIVE_MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"\x1f\x8b", b"7z\xbc\xaf\x27\x1c", b"Rar!", b"BZh", b"\xfd7zXZ")
_DOC_ID = re.compile(r"^\s*(\d{1,3})(?=[\s._\-)]|$)")
_QUOTES = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"'})
_MAX_FILENAME = 200
_MAX_TITLE = 120
_UNDECODED = re.compile(r"\(cid:\d+\)")
_UNKNOWN = "\ufffd"
# Unknown marks that open a line are bullets, unless one touches a digit or a small letter it may belong to.
_BULLET = re.compile(rf"^(?:{_UNKNOWN}\s*)+(?:(?<=\s)|(?![\da-z]))")


class DocumentRejected(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def normalise(text: str) -> str:
    """Fold case, whitespace, dashes and quotes so that quotes and keywords can be compared."""
    text = unicodedata.normalize("NFKC", text).translate(_QUOTES)
    text = re.sub(r"[‐-―]", "-", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def safe_filename(name: str) -> str:
    if not name or any(ord(ch) < 32 for ch in name) or name == ".":
        raise DocumentRejected("INVALID_FILENAME", "Filename contains invalid characters.")
    if "/" in name or "\\" in name or ".." in name:
        raise DocumentRejected("PATH_TRAVERSAL", "Filenames must not contain path separators.")
    if len(name) > _MAX_FILENAME:
        raise DocumentRejected("INVALID_FILENAME", "Filename is too long.")
    return name


def doc_id_from_filename(name: str) -> str | None:
    m = _DOC_ID.match(name)
    return f"{int(m.group(1)):02d}" if m else None


def detect_kind(data: bytes, filename: str) -> DocKind:
    """The kind the bytes show, whatever type the client declared."""
    if not data:
        raise DocumentRejected("EMPTY_FILE", "The file is empty.")
    if data.startswith(_ARCHIVE_MAGIC):
        raise DocumentRejected("ARCHIVE_REJECTED", "Archives are not accepted. Upload PDF or CSV files.")
    ext = PurePosixPath(filename).suffix.lower()
    if data[:1024].lstrip().startswith(b"%PDF-"):
        if ext != ".pdf":
            raise DocumentRejected("TYPE_MISMATCH", "File content is PDF but the extension is not .pdf.")
        if any(re.search(rb"/Encrypt\s", part) for part in (data[-65536:], data[:65536])):
            raise DocumentRejected("ENCRYPTED_PDF", "Encrypted or password-protected PDFs are not supported.")
        return "pdf"
    if ext == ".csv":
        if b"\x00" in data:
            raise DocumentRejected("UNSUPPORTED_FORMAT", "CSV contains binary data.")
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise DocumentRejected("UNSUPPORTED_ENCODING", "CSV must be UTF-8 encoded.") from exc
        return "csv"
    raise DocumentRejected("UNSUPPORTED_FORMAT", "Only text PDF and CSV files are supported.")


@dataclass
class Line:
    text: str
    start: int  # character offsets within the page text
    end: int
    bbox: tuple[float, float, float, float] | None = None  # x0, top, x1, bottom in PDF points


@dataclass
class Page:
    number: int  # physical, one-based
    text: str
    lines: list[Line]
    readable: bool
    width: float = 0.0
    height: float = 0.0


@dataclass
class Row:
    line: int  # physical, one-based line number in the file
    cells: list[str]
    raw: str
    kind: RowKind


@dataclass
class ParsedDocument:
    sha256: str
    kind: DocKind
    parser_version: str = PARSER_VERSION
    pages: list[Page] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    header: list[str] = field(default_factory=list)
    title: str = ""
    warnings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict[str, Any]) -> ParsedDocument:
        def line(ln: dict[str, Any]) -> Line:
            return Line(**{**ln, "bbox": tuple(ln["bbox"]) if ln["bbox"] else None})

        pages = [Page(**{**p, "lines": [line(ln) for ln in p["lines"]]}) for p in d["pages"]]
        return ParsedDocument(**{**d, "pages": pages, "rows": [Row(**r) for r in d["rows"]]})

    def text_at(self, page: int | None = None, row: int | None = None) -> str | None:
        if page is not None:
            return next((p.text for p in self.pages if p.number == page), None)
        return next((r.raw for r in self.rows if r.line == row), None)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_pdf(data: bytes, max_pages: int = 100) -> ParsedDocument:
    import pdfplumber  # slow to import, and the API never parses PDFs
    from pdfminer.pdfdocument import PDFEncryptionError, PDFPasswordIncorrect

    doc = ParsedDocument(sha256=sha256_hex(data), kind="pdf")
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except (PDFPasswordIncorrect, PDFEncryptionError) as exc:
        raise DocumentRejected("ENCRYPTED_PDF", "Encrypted or password-protected PDFs are not supported.") from exc
    except Exception as exc:
        raise DocumentRejected("UNSUPPORTED_PDF", "The PDF could not be opened.") from exc
    with pdf:
        if len(pdf.pages) > max_pages:
            raise DocumentRejected("PAGE_LIMIT", f"PDF has {len(pdf.pages)} pages; the limit is {max_pages}.")
        for number, source in enumerate(pdf.pages, start=1):
            page = _read_page(number, source)
            doc.pages.append(page)
            if not page.readable:  # never skipped silently: a reviewer has to look at it
                detail = "scanned_page" if source.images else "empty_page"
                doc.warnings.append({"code": "UNREADABLE_PAGE", "page": number, "detail": detail})
    doc.title = next((ln.text.strip() for p in doc.pages for ln in p.lines if ln.text.strip()), "")[:_MAX_TITLE]
    return doc


def _read_page(number: int, source: Any) -> Page:
    for char in source.chars:  # pdfplumber spells out a character it can't decode, such as "(cid:127)"
        char["text"] = _UNDECODED.sub(_UNKNOWN, char["text"])
    printed = iter(source.extract_text_lines(strip=False))  # the lines of extract_text that aren't blank, in order
    lines: list[Line] = []
    offset = 0
    for raw in source.extract_text().split("\n"):
        text = _BULLET.sub("", raw)
        bbox = _bounding_box(next(printed)["chars"], has_bullet=text != raw) if raw.strip() else None
        lines.append(Line(text, offset, offset + len(text), bbox))
        offset += len(text) + 1
    text = "\n".join(ln.text for ln in lines)
    return Page(number, text, lines, bool(text.strip()), float(source.width), float(source.height))


def _bounding_box(chars: list[dict[str, Any]], has_bullet: bool) -> tuple[float, float, float, float] | None:
    if has_bullet:
        chars = list(itertools.dropwhile(lambda c: c["text"] in (_UNKNOWN, " "), chars))
    if not chars:
        return None
    return (
        min(c["x0"] for c in chars),
        min(c["top"] for c in chars),
        max(c["x1"] for c in chars),
        max(c["bottom"] for c in chars),
    )


_TOTAL = re.compile(r"^\s*(grand\s+)?(sub)?total\b", re.I)
_NOTE = re.compile(r"^\s*(note|notes|source|\*|footnote)\b", re.I)
_NOTE_WITH_COMMAS = re.compile(r"^\s*(?:notes?|source|footnote)\s*:", re.I)  # the CSV reader splits these into cells


def parse_csv(data: bytes) -> ParsedDocument:
    """Keep every physical line, so that a citation points at the row a person sees."""
    doc = ParsedDocument(sha256=sha256_hex(data), kind="csv")
    text = data.decode("utf-8-sig")
    physical = text.splitlines()
    reader = csv.reader(io.StringIO(text))
    previous = 0
    try:
        for record in reader:
            cells = [c.strip() for c in record]
            kind = _row_kind([c for c in cells if c], header_seen=bool(doc.header))
            if kind == "header":
                doc.header = cells
            raw = "\n".join(physical[previous : reader.line_num])
            doc.rows.append(Row(previous + 1, cells, raw, kind))
            previous = reader.line_num
    except csv.Error as exc:
        raise DocumentRejected("MALFORMED_CSV", f"CSV could not be parsed near line {previous + 1}.") from exc
    if not doc.rows:
        raise DocumentRejected("EMPTY_FILE", "The CSV has no rows.")
    doc.title = next((r.cells[0] for r in doc.rows if r.kind == "title"), "")[:_MAX_TITLE]
    if not doc.header:
        doc.warnings.append({"code": "NO_HEADER", "detail": "No header row detected"})
    return doc


def _row_kind(filled: list[str], header_seen: bool) -> RowKind:
    if not filled:
        return "blank"
    if header_seen and _TOTAL.match(filled[0]):
        return "total"
    alone = len(filled) == 1
    if _NOTE_WITH_COMMAS.match(filled[0]) or (alone and _NOTE.match(filled[0])):
        return "note"
    if header_seen:
        return "note" if alone else "data"  # a lone cell below the header is a section label
    return "title" if alone else "header"


def parse_document(data: bytes, filename: str, max_pages: int = 100) -> ParsedDocument:
    kind = detect_kind(data, filename)
    doc = parse_pdf(data, max_pages=max_pages) if kind == "pdf" else parse_csv(data)
    log.info(
        "parse.done",
        doc_kind=kind,
        pages=doc.page_count,
        rows=len(doc.rows),
        warnings=len(doc.warnings),
        sha_prefix=doc.sha256[:12],
    )
    return doc
