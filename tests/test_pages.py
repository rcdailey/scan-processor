"""Page cleanup, tested on generated scans. Needs Tesseract with orientation data (`osd`)."""

from pathlib import Path

import pytest
from PIL import Image, ImageDraw
from scans import LETTER, PAPER, RECEIPT, scan_pdf, show_through, side

from scan_processor.pages import PreparedBatch, prepare


def run(tmp_path: Path, sides: list[Image.Image]) -> PreparedBatch:
    return prepare(scan_pdf(tmp_path / "scan.pdf", sides), tmp_path / "work")


def words(text: str) -> str:
    return " ".join(text.lower().split())


def test_blank_sides_are_dropped_and_printed_sides_kept(tmp_path: Path) -> None:
    batch = run(tmp_path, [side(LETTER), show_through(LETTER)])
    assert [(p.sheet, p.side) for p in batch.pages] == [(1, "front")]
    assert [(d.sheet, d.side, d.reason) for d in batch.dropped] == [(1, "back", "blank")]
    assert "total amount due 60.85" in words(batch.pages[0].text)


def test_a_side_with_only_a_small_mark_is_kept(tmp_path: Path) -> None:
    marked = side(None)
    ImageDraw.Draw(marked).line([(1200, 2900), (1420, 2860)], fill=(30, 30, 30), width=6)
    batch = run(tmp_path, [side(RECEIPT), marked])
    assert [(p.sheet, p.side) for p in batch.pages] == [(1, "front"), (1, "back")]


def test_a_sheet_fed_twice_is_dropped_once(tmp_path: Path) -> None:
    blank = side(None)
    batch = run(
        tmp_path,
        [side(LETTER), blank, side(LETTER, skew=0.4), blank, side(RECEIPT), blank],
    )
    assert [p.sheet for p in batch.pages] == [1, 3]
    double = [d for d in batch.dropped if d.reason == "double-feed"]
    assert [(d.sheet, d.detail) for d in double] == [(2, "same as sheet 1")]
    assert (tmp_path / "work" / "pages" / "page-002.png").exists()


def test_skewed_and_upside_down_pages_are_read(tmp_path: Path) -> None:
    batch = run(tmp_path, [side(LETTER, skew=2.5), side(RECEIPT, upside_down=True)])
    assert "total amount due 60.85" in words(batch.pages[0].text)
    assert "total paid by card 41.66" in words(batch.pages[1].text)


def test_pages_are_cropped_to_the_paper(tmp_path: Path) -> None:
    run(tmp_path, [side(RECEIPT), side(None)])
    with Image.open(tmp_path / "work" / "raw" / "crop-001.jpg") as cropped:
        assert abs(cropped.width - PAPER[0]) < 15
        assert abs(cropped.height - PAPER[1]) < 15


@pytest.mark.parametrize("count", [2, 4])
def test_an_all_blank_batch_keeps_nothing(tmp_path: Path, count: int) -> None:
    batch = run(tmp_path, [side(None)] * count)
    assert batch.pages == []
    assert len(batch.dropped) == count
