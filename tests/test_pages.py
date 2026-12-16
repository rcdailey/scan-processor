"""Page cleanup, tested on generated scans that mimic the scanner's output.

Each generated side is a letter-size sheet at 300 dpi on a wider gray background, as the scanner
delivers with overscan on. These tests need Tesseract with orientation data (`osd`) installed.
"""

from io import BytesIO
from pathlib import Path

import img2pdf
import pytest
from PIL import Image, ImageDraw, ImageFont

from scan_processor.pages import PreparedBatch, prepare

PAPER = (2550, 3300)
SCAN_WIDTH = 2608
BACKGROUND = 212

LETTER = [
    "Riverside Water Utility",
    "Statement date March 15 2024",
    "Account summary for service at the address on file",
    "Previous balance 41.20 paid in full, thank you",
    "Current charges for water service 38.75",
    "Current charges for wastewater service 22.10",
    "Total amount due 60.85 by April 5 2024",
    "Questions about this statement can be answered",
    "by the customer service office on weekdays",
]
RECEIPT = [
    "Corner Hardware Store",
    "Receipt for purchase on June 2 2024",
    "Garden hose fifty feet 29.99",
    "Brass nozzle 8.49",
    "Sales tax 3.18",
    "Total paid by card 41.66",
    "Returns accepted within thirty days with this receipt",
    "Thank you for shopping with your neighborhood store",
]


def side(lines: list[str] | None, *, skew: float = 0, upside_down: bool = False) -> Image.Image:
    paper = Image.new("L", PAPER, 243)
    if lines:
        draw = ImageDraw.Draw(paper)
        font = ImageFont.load_default(size=56)
        for row, line in enumerate(lines):
            draw.text((220, 260 + row * 110), line, fill=20, font=font)
    if upside_down:
        paper = paper.rotate(180)
    if skew:
        paper = paper.rotate(skew, expand=True, fillcolor=BACKGROUND)
    scan = Image.new("L", (max(SCAN_WIDTH, paper.width + 40), paper.height), BACKGROUND)
    scan.paste(paper, ((scan.width - paper.width) // 2, 0))
    return scan.convert("RGB")


def show_through(lines: list[str]) -> Image.Image:
    """A blank back side with the front's print faintly visible through the paper."""
    faint = side(lines).convert("L").point(lambda v: 243 - (243 - v) // 12)
    return faint.transpose(Image.Transpose.FLIP_LEFT_RIGHT).convert("RGB")


def scan_pdf(path: Path, sides: list[Image.Image]) -> Path:
    images = []
    for image in sides:
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=90, dpi=(300, 300))
        images.append(buffer.getvalue())
    path.write_bytes(img2pdf.convert(images))
    return path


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
