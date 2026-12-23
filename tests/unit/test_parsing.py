"""Text, offsets and highlight boxes read from PDF pages."""

from __future__ import annotations

import pytest

from diligence.parsing import Page, parse_document
from tests.fixtures.generate import _Pdf, _pdf_bytes
from tests.unit.test_citations_tools import _corpus


def _page(*lines: str) -> Page:
    return parse_document(_pdf_bytes([["Title", *lines]]), "01_a.pdf").pages[0]


def _table(rows: list[list[str]], drop: float) -> tuple[Page, list[float]]:
    """A printed table whose amounts sit `drop` points below their labels, and the height of each row's label."""
    pdf = _Pdf()
    pdf.add_page()
    heights = []
    columns = (60, 300, 420)
    for i, cells in enumerate(rows):
        baseline = 100 + 14.4 * i
        heights.append(baseline)
        for x, cell in zip(columns, cells, strict=True):
            pdf.text(x=x / pdf.k, y=(baseline + (drop if x > 60 else 0)) / pdf.k, text=cell)
    return parse_document(bytes(pdf.output()), "01_table.pdf").pages[0], heights


@pytest.mark.parametrize("drop", [0, 0.4, 0.6, 1.4, -0.6, -1.4])
def test_each_table_row_has_its_own_box(drop):
    rows = [["Item", "2024", "2025"]]
    rows += [["Revenue from software subscriptions", "10,000", "12,000"]]
    rows += [["Revenue from software services", "20,000", "22,000"]]  # shares its first 20 characters with the last
    rows += [[f"Cost line {n}", f"{n},100", f"{n},200"] for n in range(1, 9)]
    page, heights = _table(rows, drop)
    assert [ln.text for ln in page.lines] == [" ".join(r) for r in rows]
    for line, baseline in zip(page.lines, heights, strict=True):
        assert page.text[line.start : line.end] == line.text
        x0, top, x1, bottom = line.bbox
        assert top < baseline < bottom and bottom - top < 14.4
        assert x0 == pytest.approx(60, abs=1) and x1 > 420  # from the label to the last amount


def test_undecoded_bullets_are_left_out_of_text_and_boxes():
    page = _page("\x7f The lead developer has no deed.", "The lead developer has no deed.")
    assert page.text == "Title\nThe lead developer has no deed.\nThe lead developer has no deed."
    _, bullet, plain = page.lines
    assert [page.text[ln.start : ln.end] for ln in (bullet, plain)] == [plain.text] * 2
    assert bullet.bbox[0] > plain.bbox[0]


@pytest.mark.parametrize("line", ["Cash \x7f50,000", "\x7f50,000 due"])
def test_an_undecoded_character_beside_a_figure_stays_visible(line):
    text = _page(line).lines[1].text
    assert text == line.replace("\x7f", "\ufffd")


def test_a_name_after_an_undecoded_bullet_is_masked():
    lines = ["Personnel register", "\x7f Wren Aldous - Co-founder & CTO. Leads the team."]
    room = _corpus({"01_Personnel_IP_Register.pdf": _pdf_bytes([lines])})
    masked = room.masker.mask_str(room.docs[0].parsed.pages[0].text)
    assert "Aldous" not in masked and "cid" not in masked
