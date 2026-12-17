"""Duplicate candidates come from every filed document, including ones without a text layer.

Only the first test needs OCR: it files an image-only scan. The others file PDFs with real text.
"""

import shutil
from pathlib import Path

from scans import LETTER, RECEIPT, scan_pdf, side, text_pdf

from scan_processor.index import DocumentIndex

LETTER_TEXT = "\n".join(LETTER)


def filed(mirror: Path, relative: str, lines: list[str]) -> None:
    text_pdf(mirror / relative, lines)


async def test_a_filed_scan_without_text_is_found(tmp_path: Path) -> None:
    mirror = tmp_path / "documents"
    scan_pdf(mirror / "Home/120 Oak St/2024-03-15 Riverside Water - Water Bill.pdf", [side(LETTER)])
    filed(mirror, "Home/2024-06-02 Corner Hardware - Receipt.pdf", RECEIPT)
    index = DocumentIndex(mirror, tmp_path / "index")
    await index.refresh()

    found = index.candidates(LETTER_TEXT)
    assert [c.path for c in found] == [
        "Home/120 Oak St/2024-03-15 Riverside Water - Water Bill.pdf"
    ]


async def test_unrelated_text_has_no_candidates(tmp_path: Path) -> None:
    mirror = tmp_path / "documents"
    filed(mirror, "Home/2024-06-02 Corner Hardware - Receipt.pdf", RECEIPT)
    index = DocumentIndex(mirror, tmp_path / "index")
    await index.refresh()
    assert index.candidates(LETTER_TEXT) == []


async def test_files_the_standard_ignores_are_not_indexed(tmp_path: Path) -> None:
    mirror = tmp_path / "documents"
    filed(mirror, "Reference/letter.pdf", LETTER)
    filed(mirror, "Home/.hidden/letter.pdf", LETTER)
    filed(mirror, "letter.pdf", LETTER)
    index = DocumentIndex(mirror, tmp_path / "index")
    await index.refresh()
    assert index.candidates(LETTER_TEXT) == []


async def test_removed_files_drop_out_and_the_index_survives_a_restart(tmp_path: Path) -> None:
    mirror = tmp_path / "documents"
    filed(mirror, "Home/a/2024-03-15 Riverside Water - Water Bill.pdf", LETTER)
    filed(mirror, "Home/b/2024-03-15 Riverside Water - Water Bill.pdf", LETTER)
    index = DocumentIndex(mirror, tmp_path / "index")
    await index.refresh()
    shutil.rmtree(mirror / "Home" / "a")
    await index.refresh()

    restarted = DocumentIndex(mirror, tmp_path / "index")
    found = restarted.candidates(LETTER_TEXT)
    assert [c.path for c in found] == ["Home/b/2024-03-15 Riverside Water - Water Bill.pdf"]
