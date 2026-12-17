"""Generated scans that mimic the scanner's output, free of any real document.

Each generated side is a letter-size sheet at 300 dpi on a wider gray background, as the scanner
delivers with overscan on.
"""

from io import BytesIO
from pathlib import Path

import img2pdf
import pikepdf
from PIL import Image, ImageDraw, ImageFont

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


PINK = (245, 190, 210)
CARD = (1200, 1800)  # 4 by 6 inches at 300 dpi


def card(
    lines: list[str] | None,
    *,
    color: tuple[int, int, int] = PINK,
    size: tuple[int, int] = CARD,
    landscape: bool = False,
) -> Image.Image:
    """A side of a card or other paper of `size` and `color`, as the scanner delivers it."""
    width, height = (size[1], size[0]) if landscape else size
    paper = Image.new("RGB", (width, height), color)
    if lines:
        draw = ImageDraw.Draw(paper)
        font = ImageFont.load_default(size=56)
        for row, line in enumerate(lines):
            draw.text((100, 120 + row * 110), line, fill=(25, 25, 60), font=font)
    scan = Image.new("RGB", (SCAN_WIDTH, height), (BACKGROUND,) * 3)
    scan.paste(paper, ((SCAN_WIDTH - width) // 2, 0))
    return scan


def show_through(lines: list[str]) -> Image.Image:
    """A blank back side with the front's print faintly visible through the paper."""
    faint = side(lines).convert("L").point(lambda v: 243 - (243 - v) // 12)
    return faint.transpose(Image.Transpose.FLIP_LEFT_RIGHT).convert("RGB")


def text_pdf(path: Path, lines: list[str]) -> Path:
    """A one-page PDF with real text, like a document saved electronically; needs no OCR."""
    pdf = pikepdf.new()
    font = pdf.make_indirect(
        pikepdf.Dictionary(
            Type=pikepdf.Name.Font, Subtype=pikepdf.Name.Type1, BaseFont="/Helvetica"
        )
    )
    shown = " ".join(f"({line}) Tj T*" for line in lines)
    content = f"BT /F1 12 Tf 14 TL 72 720 Td {shown} ET".encode()
    pdf.add_blank_page(page_size=(612, 792))
    page = pdf.pages[0]
    page.Resources = pikepdf.Dictionary(Font=pikepdf.Dictionary(F1=font))
    page.Contents = pdf.make_stream(content)
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.save(path)
    return path


def scan_pdf(path: Path, sides: list[Image.Image]) -> Path:
    """An image-only PDF of `sides`, like the Pi uploads."""
    images = []
    for image in sides:
        buffer = BytesIO()
        image.save(buffer, format="JPEG", quality=90, dpi=(300, 300))
        images.append(buffer.getvalue())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(img2pdf.convert(images))
    return path
