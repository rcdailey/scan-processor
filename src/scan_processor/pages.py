"""Page cleanup: turns a raw scan into upright, straight, cropped, searchable pages.

The Pi delivers one image-only PDF per batch, each page a full-width duplex scan with the scanner's
gray background visible at the sides (overscan). This module drops blank sides and sheets fed
twice, removes show-through and whitens the paper (`show_through`, which records what it removed
under `cleanup/`), crops to the paper, straightens and rotates each page, and adds a text layer.
It never drops a page it is unsure about: every threshold below errs toward keeping.
"""

import asyncio
import difflib
import json
import logging
import os
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import img2pdf
import numpy as np
import ocrmypdf
import pikepdf
import pypdfium2
from numpy.typing import NDArray

from scan_processor import logs, show_through

# A side counts as blank only when almost no pixel is ink-dark after the paper's shading and
# show-through from the other side are flattened. Measured on real scans: blank sides with
# show-through score below 0.005 % and pages with print score several percent, so 0.01 % keeps
# anything with even a small handwritten mark.
BLANK_INK_FRACTION = 0.0001
INK_LEVEL = 140

# Paper is brighter than the scanner's background. A column (or row) is background while its
# bright pixels stay this far below the paper's brightness.
BACKGROUND_MARGIN = 12

# Two sheets in a row count as one sheet fed twice only when both carry enough text to compare
# and that text is nearly identical; differing OCR noise between two scans of a sheet stays above
# this ratio, while different statements from one sender differ in dates and amounts.
DOUBLE_FEED_MIN_CHARS = 200
DOUBLE_FEED_SIMILARITY = 0.97

PREVIEW_DPI = 100

# Tesseract's orientation confidence for an upside-down real bill measured about 7, below
# OCRmyPDF's default threshold of 14, though the detected direction was right. Pages without
# enough text to reach this lower threshold stay as scanned.
ROTATE_CONFIDENCE = 2.0

# OCRmyPDF defaults to one job per CPU of the node, not the pod's share, which exhausts the pod's
# memory on large nodes. Four keeps a batch quick within the limit.
OCR_JOBS = 4


@dataclass
class KeptPage:
    page: int  # 1-based position in prepared.pdf
    sheet: int
    side: str
    text: str


@dataclass
class DroppedPage:
    sheet: int
    side: str
    reason: str  # "blank" or "double-feed"
    detail: str


@dataclass
class PreparedBatch:
    pages: list[KeptPage]
    dropped: list[DroppedPage]

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(asdict(self), indent=2))

    @classmethod
    def load(cls, path: Path) -> PreparedBatch:
        data = json.loads(path.read_text())
        return cls(
            pages=[KeptPage(**p) for p in data["pages"]],
            dropped=[DroppedPage(**d) for d in data["dropped"]],
        )


def is_blank(gray: NDArray[np.uint8]) -> bool:
    h, w = gray.shape
    margin = int(min(h, w) * 0.04)  # paper edges and their shadows are not content
    inner = gray[margin : h - margin, margin : w - margin]
    small = cv2.resize(inner, None, fx=0.125, fy=0.125, interpolation=cv2.INTER_AREA)
    background = cv2.resize(cv2.medianBlur(small, 21), (inner.shape[1], inner.shape[0]))
    flattened = cv2.divide(inner, background, scale=255)
    return float((flattened < INK_LEVEL).mean()) < BLANK_INK_FRACTION


def _paper_span(profile: NDArray[np.float64]) -> tuple[int, int]:
    """Start and end of the paper along one axis, or the whole axis when unclear."""
    n = len(profile)
    paper = float(np.median(profile[int(n * 0.4) : int(n * 0.6)]))
    is_paper = profile >= paper - BACKGROUND_MARGIN
    run = 10

    def first_run(indices: range) -> int | None:
        count = 0
        for i in indices:
            count = count + 1 if is_paper[i] else 0
            if count == run:
                return i - (run - 1) * indices.step
        return None

    start = first_run(range(n))
    end = first_run(range(n - 1, -1, -1))
    if start is None or end is None or end - start < n * 0.3:
        return 0, n
    return start, end + 1


def paper_region(image: NDArray[np.uint8]) -> show_through.Region:
    """Rows and columns of the scan the paper covers, without the scanner's background."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    left, right = _paper_span(np.percentile(gray, 90, axis=0))
    top, bottom = _paper_span(np.percentile(gray, 90, axis=1))
    return slice(top, bottom), slice(left, right)


def _normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _same_sheet(a: str, b: str) -> bool:
    a, b = _normalized(a), _normalized(b)
    if min(len(a), len(b)) < DOUBLE_FEED_MIN_CHARS:
        return False
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= DOUBLE_FEED_SIMILARITY


def _read(path: Path, index: int) -> NDArray[np.uint8]:
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"page {index + 1} is not a readable image")
    return np.asarray(image, dtype=np.uint8)


def _extract_images(scan: Path, out_dir: Path) -> list[Path]:
    paths = []
    with pikepdf.open(scan) as pdf:
        for number, page in enumerate(pdf.pages, start=1):
            (_, raw), *_ = page.get_images().items()
            if not isinstance(raw, pikepdf.Stream):
                raise ValueError(f"page {number} has no image stream")
            stem = out_dir / f"raw-{number:03d}"
            paths.append(Path(pikepdf.PdfImage(raw).extract_to(fileprefix=str(stem))))
    return paths


class CleanupFailed(Exception):
    pass


# Cleanup allocates and frees arrays of about 130 MB at every step. glibc hands allocations that
# large back to the kernel when freed, so each step faulted fresh pages in again: on a 40-side
# batch, about half of cleanup's time was the kernel's. These tunables keep freed memory in the
# process for reuse. Cleanup therefore runs in its own process: the memory is returned when it
# exits, and running out of memory fails the batch instead of restarting the service.
ALLOCATOR_TUNABLES = "glibc.malloc.mmap_max=0:glibc.malloc.trim_threshold=4294967295"


async def prepare_in_process(scan: Path, work: Path) -> None:
    """`prepare` in a child process; its log goes to this process's output, and its error, if
    any, is raised here as CleanupFailed with the same text."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        __name__,
        str(scan),
        str(work),
        stdout=asyncio.subprocess.PIPE,
        env={**os.environ, "GLIBC_TUNABLES": ALLOCATOR_TUNABLES},
    )
    try:
        error, _ = await process.communicate()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    code = await process.wait()
    if code < 0:
        raise CleanupFailed(f"page cleanup was killed by signal {-code}, likely out of memory")
    if code:
        # The child prints the reason last; any library output on stdout comes before it.
        lines = error.decode(errors="replace").strip().splitlines()
        raise CleanupFailed(lines[-1] if lines else f"page cleanup exited with code {code}")


def prepare(scan: Path, work: Path) -> PreparedBatch:
    """Clean `scan` into `work/prepared.pdf`, page previews, and `work/pages.json`."""
    work.mkdir(parents=True, exist_ok=True)
    raw_dir = work / "raw"
    raw_dir.mkdir(exist_ok=True)

    cleanup_dir = work / "cleanup"
    cleanup_dir.mkdir(exist_ok=True)
    cleanup: dict[str, dict[str, object]] = {}

    sides: list[_Side] = []
    dropped: list[DroppedPage] = []
    raws = _extract_images(scan, raw_dir)
    # The scanner delivers each sheet as front then back; a lone last side has no partner.
    for first in range(0, len(raws), 2):
        sheet = first // 2 + 1
        images = [_read(raws[index], index) for index in range(first, min(first + 2, len(raws)))]
        regions = [paper_region(image) for image in images]
        # Blank detection reads each side as scanned, before any cleanup.
        blank = [is_blank(np.asarray(cv2.cvtColor(i, cv2.COLOR_BGR2GRAY))) for i in images]
        for offset, result in enumerate(_clean(images, regions, blank)):
            side = "front" if offset == 0 else "back"
            name = f"side-{first + offset + 1:03d}"
            if result is None:
                cleanup[name] = {"sheet": sheet, "side": side, "skipped": "blank"}
                dropped.append(DroppedPage(sheet, side, "blank", "no marks found"))
                continue
            cleanup[name] = {"sheet": sheet, "side": side, **result.measurements}
            removed_layer = cleanup_dir / f"{name}-removed.jpg"
            cv2.imwrite(str(removed_layer), result.removed, [cv2.IMWRITE_JPEG_QUALITY, 80])
            cropped = raw_dir / f"crop-{first + offset + 1:03d}.jpg"
            crop = result.image[regions[offset]]
            cv2.imwrite(str(cropped), crop, [cv2.IMWRITE_JPEG_QUALITY, 90])
            sides.append(_Side(sheet, side, cropped))
    (cleanup_dir / "measurements.json").write_text(json.dumps(cleanup, indent=2))

    pages: list[KeptPage] = []
    if sides:
        ocr_pdf = _ocr(sides, work)
        removed = _drop_double_feeds(sides, dropped)
        pages = [KeptPage(0, s.sheet, s.side, s.text.strip()) for s in sides if s not in removed]
        _write_pages(ocr_pdf, [sides.index(s) for s in removed], pages, work)

    dropped.sort(key=lambda d: (d.sheet, d.side != "front"))
    batch = PreparedBatch(pages, dropped)
    batch.save(work / "pages.json")
    return batch


def _clean(
    images: list[NDArray[np.uint8]], regions: list[show_through.Region], blank: list[bool]
) -> list[show_through.CleanedSide | None]:
    """One sheet's sides without show-through; None for a blank side, which is dropped unread.

    A blank side has no print that could show through onto its other side, so a sheet with one
    blank side cleans its printed side alone.
    """
    printed = [i for i, is_blank_side in enumerate(blank) if not is_blank_side]
    cleaned: list[show_through.CleanedSide | None] = [None] * len(images)
    if len(printed) == 2:
        cleaned[:] = show_through.clean_sheet(images[0], images[1], *regions)
    elif printed:
        (only,) = printed
        cleaned[only] = show_through.clean_side(images[only], regions[only])
    return cleaned


@dataclass(eq=False)
class _Side:
    sheet: int
    side: str
    image: Path
    text: str = ""


def _ocr(sides: list[_Side], work: Path) -> Path:
    """Straighten, rotate, and add a text layer; fills in each side's text."""
    assembled = work / "assembled.pdf"
    layout = img2pdf.get_fixed_dpi_layout_fun((300, 300))
    assembled.write_bytes(img2pdf.convert([str(s.image) for s in sides], layout_fun=layout))
    ocr_pdf = work / "ocr.pdf"
    sidecar = work / "ocr.txt"
    ocrmypdf.ocr(
        assembled,
        ocr_pdf,
        language=["eng"],
        rotate_pages=True,
        rotate_pages_threshold=ROTATE_CONFIDENCE,
        jobs=OCR_JOBS,
        deskew=True,
        sidecar=sidecar,
        optimize=1,
        output_type="pdf",
        progress_bar=False,
    )
    for side, text in zip(sides, sidecar.read_text().split("\f"), strict=False):
        side.text = text
    return ocr_pdf


def _drop_double_feeds(sides: list[_Side], dropped: list[DroppedPage]) -> list[_Side]:
    """Find sheets that repeat the sheet before them; returns their sides."""
    sheets: dict[int, list[_Side]] = {}
    for side in sides:
        sheets.setdefault(side.sheet, []).append(side)

    removed: list[_Side] = []
    previous: list[_Side] | None = None
    for sheet_sides in sheets.values():
        text = "\n".join(s.text for s in sheet_sides)
        if previous and _same_sheet("\n".join(s.text for s in previous), text):
            detail = f"same as sheet {previous[0].sheet}"
            dropped.extend(DroppedPage(s.sheet, s.side, "double-feed", detail) for s in sheet_sides)
            removed.extend(sheet_sides)
            continue
        previous = sheet_sides
    return removed


def _write_pages(ocr_pdf: Path, remove: list[int], pages: list[KeptPage], work: Path) -> None:
    """Write prepared.pdf without the removed positions, plus a preview image per page."""
    prepared = work / "prepared.pdf"
    with pikepdf.open(ocr_pdf) as pdf:
        for position in sorted(remove, reverse=True):
            del pdf.pages[position]
        pdf.save(prepared)

    previews = work / "pages"
    previews.mkdir(exist_ok=True)
    document = pypdfium2.PdfDocument(prepared)
    try:
        for number, page in enumerate(pages, start=1):
            page.page = number
            bitmap = document[number - 1].render(scale=PREVIEW_DPI / 72)
            bitmap.to_pil().save(previews / f"page-{number:03d}.png")
    finally:
        document.close()


if __name__ == "__main__":
    logs.configure()
    try:
        prepare(Path(sys.argv[1]), Path(sys.argv[2]))
    except Exception as failure:
        logging.getLogger(__name__).exception("page cleanup failed")
        # The one line on stdout: the reason the parent reports for the batch.
        print(f"{type(failure).__name__}: {failure}")
        sys.exit(1)
