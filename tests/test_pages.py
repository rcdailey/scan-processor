"""Page cleanup, tested on generated scans.

Blank detection and cropping are image checks and run without OCR. The OCR-dependent behavior
(rotation, straightening, double-feed detection on the read text) is checked on one shared batch,
so Tesseract (with orientation data, `osd`) runs once for the module.
"""

from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray
from PIL import Image, ImageDraw
from scans import LETTER, PAPER, RECEIPT, scan_pdf, show_through, side

from scan_processor.pages import PreparedBatch, is_blank, paper_region, prepare


def gray(image: Image.Image) -> NDArray[np.uint8]:
    return np.asarray(image.convert("L"), dtype=np.uint8)


def words(text: str) -> str:
    return " ".join(text.lower().split())


def marked() -> Image.Image:
    image = side(None)
    ImageDraw.Draw(image).line([(1200, 2900), (1420, 2860)], fill=(30, 30, 30), width=6)
    return image


@pytest.mark.parametrize(
    ("image", "blank"),
    [
        (side(None), True),
        (show_through(LETTER), True),
        (marked(), False),
        (side(RECEIPT), False),
    ],
    ids=["empty", "show-through", "small-mark", "printed"],
)
def test_only_sides_without_marks_count_as_blank(image: Image.Image, blank: bool) -> None:
    assert is_blank(gray(image)) is blank


def test_pages_are_cropped_to_the_paper() -> None:
    bgr = np.ascontiguousarray(np.asarray(side(RECEIPT), dtype=np.uint8)[:, :, ::-1])
    height, width = bgr[paper_region(bgr)].shape[:2]
    assert abs(width - PAPER[0]) < 15
    assert abs(height - PAPER[1]) < 15


@pytest.fixture(scope="module")
def batch(tmp_path_factory: pytest.TempPathFactory) -> tuple[PreparedBatch, Path]:
    """Sheet 1 skewed with show-through on the back, sheet 2 the same sheet fed again, sheet 3
    upside down."""
    root = tmp_path_factory.mktemp("batch")
    sides = [
        side(LETTER, skew=2.5),
        show_through(LETTER),
        side(LETTER, skew=0.4),
        side(None),
        side(RECEIPT, upside_down=True),
        side(None),
    ]
    return prepare(scan_pdf(root / "scan.pdf", sides), root / "work"), root / "work"


def test_blank_sides_and_a_repeated_sheet_are_dropped(batch: tuple[PreparedBatch, Path]) -> None:
    prepared, work = batch
    assert [(p.page, p.sheet, p.side) for p in prepared.pages] == [(1, 1, "front"), (2, 3, "front")]
    assert [(d.sheet, d.side, d.reason, d.detail) for d in prepared.dropped] == [
        (1, "back", "blank", "no marks found"),
        (2, "front", "double-feed", "same as sheet 1"),
        (2, "back", "blank", "no marks found"),
        (3, "back", "blank", "no marks found"),
    ]
    assert sorted(p.name for p in (work / "pages").iterdir()) == ["page-001.png", "page-002.png"]


def test_skewed_and_upside_down_pages_are_read(batch: tuple[PreparedBatch, Path]) -> None:
    prepared, _ = batch
    assert "total amount due 60.85" in words(prepared.pages[0].text)
    assert "total paid by card 41.66" in words(prepared.pages[1].text)


def test_an_all_blank_batch_keeps_nothing(tmp_path: Path) -> None:
    prepared = prepare(scan_pdf(tmp_path / "scan.pdf", [side(None)] * 4), tmp_path / "work")
    assert prepared.pages == []
    assert len(prepared.dropped) == 4
