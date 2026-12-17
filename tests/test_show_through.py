"""Show-through disappears; everything printed or written on the side itself stays.

The sheet is generated: each side's own print, plus a faint mirrored copy of the other side's
print, as a scanner sees through paper (measured on real scans at about a tenth of the print's
darkness, keeping a trace of its color). Faint marks sit both on bare paper and right behind
dark print on the other side, where only the show-through's share may go.
"""

import cv2
import numpy as np
import pytest
from numpy.typing import NDArray

from scan_processor.show_through import clean_sheet

Image = NDArray[np.uint8]
HEIGHT, WIDTH = 1650, 1275  # letter size at 150 dpi keeps the test quick
PAPER = (243, 243, 243)
BLACK = (20, 20, 20)
RED = (40, 40, 200)  # BGR
PALE_PINK = (214, 212, 238)  # a printed tint, about 27 levels below the paper
YELLOW = (60, 235, 245)  # highlighter
GRAY = (150, 150, 150)  # gray print, about 90 levels below the paper
PENCIL = (198, 198, 198)  # a light pencil mark, about 45 levels below the paper
FADED = (213, 213, 213)  # faded receipt print, about 30 levels below the paper

# (top, bottom, left, right) on the front; the back's areas are given in front coordinates too,
# so "behind" reads directly. Each is mirrored when drawn on the back.
TEXT = (150, 450, 150, 600)
BANNER = (600, 900, 150, 1100)
FILL = (1000, 1200, 700, 1100)  # on the back, with nothing behind it
GRAY_TEXT = (200, 260, 200, 550)  # on the back, behind the front's black text
HIGHLIGHT = (300, 340, 200, 550)  # on the back, behind the front's black text
PENCIL_MARK = (1300, 1310, 200, 500)  # on the back, with nothing behind it
PENCIL_BEHIND = (700, 710, 200, 500)  # on the back, behind the front's red banner
FADED_TEXT = (1000, 1120, 150, 600)  # on the back, with nothing behind it


def area(box: tuple[int, int, int, int]) -> tuple[slice, slice]:
    top, bottom, left, right = box
    return slice(top, bottom), slice(left, right)


def text_lines(image: Image, box: tuple[int, int, int, int], color: tuple[int, ...]) -> None:
    top, bottom, left, right = box
    for y in range(top, bottom, 30):
        image[y : y + 12, left:right] = color


def mirrored(box: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    top, bottom, left, right = box
    return top, bottom, WIDTH - right, WIDTH - left


def seen_through(print_: Image) -> Image:
    """The faint copy of a side's print that shows on the other side, mirrored."""
    darkness = 243 - print_.astype(np.float32)
    return np.asarray(cv2.flip(243 - darkness * 0.1, 1), dtype=np.float32)


@pytest.fixture(scope="module")
def sheet() -> tuple[Image, Image, Image, Image]:
    """(front as printed, back as printed, front cleaned, back cleaned)."""
    front = np.full((HEIGHT, WIDTH, 3), PAPER, np.uint8)
    text_lines(front, TEXT, BLACK)
    front[area(BANNER)] = RED
    back = np.full((HEIGHT, WIDTH, 3), PAPER, np.uint8)
    back[area(mirrored(FILL))] = PALE_PINK
    text_lines(back, mirrored(GRAY_TEXT), GRAY)
    back[area(mirrored(HIGHLIGHT))] = YELLOW
    back[area(mirrored(PENCIL_MARK))] = PENCIL
    back[area(mirrored(PENCIL_BEHIND))] = PENCIL
    text_lines(back, mirrored(FADED_TEXT), FADED)

    rng = np.random.default_rng(7)

    def scanned(own: Image, other: Image) -> Image:
        # Where this side has print, the other side's ghost darkens it a little more.
        ink = own.astype(np.float32) * seen_through(other) / 243
        noise = rng.normal(0, 2, own.shape)
        return np.asarray(np.clip(ink + noise, 0, 255), dtype=np.uint8)

    scanned_front, scanned_back = scanned(front, back), scanned(back, front)
    whole = (slice(0, HEIGHT), slice(0, WIDTH))
    cleaned_front, cleaned_back = clean_sheet(scanned_front, scanned_back, whole, whole)
    return front, back, cleaned_front.image, cleaned_back.image


def darkness(image: Image, box: tuple[int, int, int, int]) -> float:
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)[area(box)]
    return 255 - float(gray.mean())


def chroma(image: Image, box: tuple[int, int, int, int]) -> float:
    lab = cv2.cvtColor(image[area(box)], cv2.COLOR_BGR2LAB).astype(np.float32)
    return float(np.hypot(lab[..., 1] - 128, lab[..., 2] - 128).mean())


def test_ghosts_of_text_and_of_a_solid_fill_turn_white(
    sheet: tuple[Image, Image, Image, Image],
) -> None:
    _, _, _, back = sheet
    # Behind the front's text and banner, away from the back's own marks.
    assert darkness(back, mirrored((400, 450, 150, 600))) < 3
    assert darkness(back, mirrored(BANNER)) < 3


def test_the_sides_own_print_and_writing_stay(sheet: tuple[Image, Image, Image, Image]) -> None:
    front, back, cleaned_front, cleaned_back = sheet
    # Print and marks keep their darkness within a few levels once the paper is evened out
    # (paper 243 becomes 255, so every tone lightens in proportion).
    for printed, cleaned, box in (
        (front, cleaned_front, (TEXT[0], TEXT[0] + 12, TEXT[2], TEXT[3])),
        (front, cleaned_front, BANNER),
        (back, cleaned_back, mirrored(FILL)),
        (back, cleaned_back, mirrored((GRAY_TEXT[0], GRAY_TEXT[0] + 12, *GRAY_TEXT[2:]))),
        (back, cleaned_back, mirrored(PENCIL_MARK)),
        (back, cleaned_back, mirrored(PENCIL_BEHIND)),
        (back, cleaned_back, mirrored((FADED_TEXT[0], FADED_TEXT[0] + 12, *FADED_TEXT[2:]))),
    ):
        evened = np.asarray(np.minimum(printed * (255 / 243), 255), dtype=np.uint8)
        assert darkness(cleaned, box) == pytest.approx(darkness(evened, box), abs=6), box
    # Tints and colors stay too: the pale fill on bare paper and the highlighter behind text.
    assert chroma(cleaned_back, mirrored(FILL)) > 0.7 * chroma(back, mirrored(FILL))
    assert chroma(cleaned_back, mirrored(HIGHLIGHT)) > 0.8 * chroma(back, mirrored(HIGHLIGHT))
    assert chroma(cleaned_front, BANNER) > 0.9 * chroma(front, BANNER)


def test_paper_turns_white(sheet: tuple[Image, Image, Image, Image]) -> None:
    _, _, front, back = sheet
    blank = (1450, 1600, 150, 1100)
    assert darkness(front, blank) < 1
    assert darkness(back, mirrored(blank)) < 1
