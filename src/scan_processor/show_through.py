"""Removes show-through: print from the other side of the sheet, faintly visible through the paper.

The method follows Sharma, "Show-through cancellation in scans of duplex printed documents"
(IEEE Transactions on Image Processing, 2001). Light that enters the paper is partly absorbed by
the print on the other side, so in optical density (-log10 of the brightness relative to bare
paper) a scanned side is its own print plus a faint, slightly blurred, mirrored copy of the other
side's absorptance (1 - brightness). The scanner reads both sides in one pass, so that copy lines
up with this side to within about a pixel.

Each side goes through four steps:

1. Even out the paper: divide each color channel by the local paper brightness, so shading
   becomes plain paper. The local level may not drop far below the side's overall paper level,
   so a large pale fill is not mistaken for darker paper.
2. Register: find the blur and placement of the other side's mirrored print that best explain
   this side's bare paper. The sides can be rotated slightly against each other, so offsets are
   measured across the page and an affine map is fitted through them.
3. Fit the show-through strength per color channel and per tile on bare paper, then subtract the
   predicted show-through everywhere. Where the other side has print, this side's own marks are
   darkened by the same amount, so subtracting it leaves them as they were, including faint marks
   right behind dark print.
4. Turn the paper white: remove the bare paper's remaining density, then let tones within the
   paper's own grain become white. The grain is measured per side, and tones are read through a
   slight blur, so isolated grain goes while thin strokes, which are coherent, keep their tone.

Nothing is classified pixel by pixel, so no blotches form where show-through is near a cut-off,
and print beside show-through is treated like bare paper.

Limits: where the paper stretched so the sides are misaligned by more than about a pixel, faint
outlines of the show-through remain. Marks on this side about as faint as the paper grain
lighten or become white (the measured grain is in the diagnostics). Sides of different sizes
cannot be lined up and only get steps 1 and 4.

Values were measured on 300 dpi color scans from the iX500; sizes are in pixels at 300 dpi.
"""

from dataclasses import dataclass
from typing import Any, NamedTuple

import cv2
import numpy as np
from cv2.typing import MatLike
from numpy.typing import NDArray

Image = NDArray[np.uint8]
Region = tuple[slice, slice]
Floats = NDArray[np.float32]
Mask = NDArray[np.bool_]

# Step 1: the local paper level follows shading up to this far below the side's paper level.
ENVELOPE_FLOOR = 12

# Steps 2 to 4 measure on bare paper: pixels lighter than this density (about 40 % darker than
# the paper) and at least PRINT_MARGIN pixels from anything darker.
PRINT_DENSITY = 0.22
PRINT_MARGIN = 7

# Step 2: show-through measured with a blur of 0.7 to 1.4 pixels and offsets within 3.5 pixels.
# Offsets are measured over the page and per window of about 2.7 inches; a window needs this
# many bare pixels, of which this many in front of the other side's print.
BLURS = (0.7, 1.0, 1.4, 2.0, 2.8)
MAX_SHIFT = 4
REGISTER_SAMPLES = (50_000, 20_000)  # bare pixels compared, for the page and per window
REGISTER_WINDOW = 800
REGISTER_MIN_BARE = 20_000
REGISTER_MIN_GHOST = 5_000

# Step 3: the strength varied up to fourfold across one sheet (paper thickness and contact), so
# it is fitted per tile of about 1.3 inches. A tile needs this many bare pixels, of which this
# many lie in front of the other side's print; other tiles use the side's median strength.
TILE = 400
TILE_MIN_BARE = 5000
TILE_MIN_GHOST = 1500
GHOST_SIGNAL = 0.2

# Step 4: tones read through this blur turn white below 1.5 grain widths (robust standard
# deviations of the bare paper) and stay as they are above 3, with a ramp between.
GRAIN_BLUR = 1.2
GRAIN_KNEE = (1.5, 3.0)
# The grain is measured per tile, up to LOCAL_GRAIN times the side's; MIN_GRAIN is a floor for
# perfectly clean input, such as generated images, where the grain measures zero.
LOCAL_GRAIN = 2.0
MIN_GRAIN = 0.002
SAMPLE_STEP = 8

# Diagnostics: a pixel counts as changed by a step when that step lightens it by at least this
# many levels. The removed-layer image is this many times darker than what was removed.
CHANGED_LEVELS = 8
REMOVED_CONTRAST = 4


@dataclass
class CleanedSide:
    """One side after cleanup, with what the cleanup did, so a lost mark can be traced later."""

    image: Image
    # What the cleanup took away from the evened-out side, REMOVED_CONTRAST times darker, at
    # half size (every other pixel): show-through shows as the other side's mirrored print, lost
    # content as itself.
    removed: Image
    # Plain numbers and lists, for JSON: what each step measured and how much it changed.
    measurements: dict[str, Any]


def clean_sheet(
    front: Image, back: Image, front_paper: Region, back_paper: Region
) -> tuple[CleanedSide, CleanedSide]:
    """Both sides of one sheet without show-through, as full scans (not yet cropped).

    `front_paper` and `back_paper` are where the paper lies in each scan.
    """
    front_side, back_side = _Side(front, front_paper), _Side(back, back_paper)
    if front.shape != back.shape:
        return front_side.clean(None), back_side.clean(None)
    return front_side.clean(back_side), back_side.clean(front_side)


def clean_side(image: Image, paper: Region) -> CleanedSide:
    """A side scanned without its other side: only its paper is evened out and whitened."""
    return _Side(image, paper).clean(None)


def paper_level(channel: Image, paper: Region) -> float:
    """The bare paper's brightness: the bright end of the sheet with print and noise smoothed."""
    small = cv2.resize(channel[paper], None, fx=0.125, fy=0.125, interpolation=cv2.INTER_AREA)
    return float(np.percentile(cv2.medianBlur(small, 5), 95))


class _Side:
    """One scanned side in optical density, its paper evened out (step 1)."""

    def __init__(self, image: Image, paper: Region) -> None:
        self.paper = paper
        self.levels = [paper_level(np.ascontiguousarray(image[..., c]), paper) for c in range(3)]
        self.density = np.empty(image.shape, np.float32)
        for c, level in enumerate(self.levels):
            channel = np.ascontiguousarray(image[..., c])
            brightness = channel.astype(np.float32) / _local_paper(channel, level)
            self.density[..., c] = _density(np.clip(brightness, 1e-3, 1, out=brightness))
        gray = self.density.mean(axis=2)
        printed = cv2.dilate(
            (gray > PRINT_DENSITY).astype(np.uint8), np.ones((2 * PRINT_MARGIN + 1,) * 2, np.uint8)
        )
        self.bare: Mask = _within(gray.shape, paper) & (printed == 0)

    def behind(self) -> Floats:
        """This side's absorptance as seen from the other side of the sheet: mirrored."""
        return _f32(cv2.flip(1 - _brightness(self.density), 1))

    def mirrored_paper(self) -> Mask:
        return _within(self.density.shape[:2], self.paper)[:, ::-1]

    def clean(self, other: _Side | None) -> CleanedSide:
        evened = self.density
        cleaned = evened.copy()
        measurements: dict[str, Any] = {"paper_level": [round(v, 1) for v in self.levels]}

        # 2 and 3: subtract the other side's show-through, fitted on bare paper it covers.
        fit_area = self.bare if other is None else self.bare & other.mirrored_paper()
        behind = None if other is None else other.behind()
        # Without print behind enough bare paper, there is nothing to fit or remove.
        if behind is not None and (behind[..., 1][fit_area] > GHOST_SIGNAL).sum() >= TILE_MIN_GHOST:
            registration = _register(evened[..., 1], behind[..., 1], fit_area)
            strengths, tiles = [], []
            for c in range(3):
                blurred = _f32(cv2.GaussianBlur(behind[..., c], (0, 0), registration.blur))
                ghost = _placed(blurred, registration.matrix)
                strength, fitted = _strength(evened[..., c], ghost, fit_area)
                cleaned[..., c] -= strength * ghost
                strengths.append(fitted)
                tiles.append(len(fitted))
            green = strengths[1]
            measurements |= registration.measurements | {
                "strength": [round(float(np.median(s)), 4) if s else 0.0 for s in strengths],
                "strength_range": [round(min(green), 4), round(max(green), 4)] if green else [],
                "tiles_fitted": tiles,
            }

        # 4: the bare paper's own density, then the grain, become white.
        # Medians over every SAMPLE_STEP-th bare pixel: hundreds of thousands, as exact as all.
        bare = np.flatnonzero(self.bare)[::SAMPLE_STEP]
        offsets = [
            float(np.median(cleaned[..., c].ravel()[bare])) if bare.size else 0.0 for c in range(3)
        ]
        cleaned -= np.asarray(offsets, np.float32)
        subtracted = np.maximum(cleaned, 0)
        # The tone is read before clipping, so the paper's grain averages out under the blur.
        channels = cv2.split(cleaned)
        darkest = cv2.max(cv2.max(channels[0], channels[1]), channels[2])
        tone = _f32(cv2.GaussianBlur(darkest, (0, 0), GRAIN_BLUR))
        paper, grain = _grain(tone, self.bare)
        low = paper + GRAIN_KNEE[0] * grain
        keep = np.clip((tone - low) / ((GRAIN_KNEE[1] - GRAIN_KNEE[0]) * grain), 0, 1)
        final = subtracted * keep[..., None]

        # Diagnostics read every other row and column: the same shares for a quarter of the work.
        half = (slice(None, None, 2), slice(None, None, 2))
        before = np.maximum(evened[half] - np.asarray(offsets, np.float32), 0)
        before_levels, subtracted_levels, final_levels = (
            _levels(d) for d in (before, subtracted[half], final[half])
        )
        inside = _within(final.shape[:2], self.paper)[half]
        measurements |= {
            "paper_density": [round(v, 4) for v in offsets],
            "grain_range": [
                round(float(grain[self.paper].min()), 4),
                round(float(grain[self.paper].max()), 4),
            ],
            "show_through_changed_pct": _changed_pct(before_levels, subtracted_levels, inside),
            "grain_changed_pct": _changed_pct(subtracted_levels, final_levels, inside),
        }
        return CleanedSide(
            image=_levels(final),
            removed=_levels(np.clip(before - final[half], 0, None) * REMOVED_CONTRAST),
            measurements=measurements,
        )


class _Registration(NamedTuple):
    blur: float
    # Maps each pixel of this side to where the other side's mirrored print behind it lies, as
    # an affine matrix for warpAffine with WARP_INVERSE_MAP.
    matrix: Floats
    measurements: dict[str, Any]


def _register(density: Floats, behind: Floats, area: Mask) -> _Registration:
    """The blur and placement of the other side's mirrored print that best explain this side's
    bare paper. The sides can be slightly rotated against each other (measured: the offset
    drifting 2.5 pixels across a page), so offsets are measured per window and an affine map
    is fitted through them; with too few usable windows, one offset is used for the page."""
    candidates = [_f32(cv2.GaussianBlur(behind, (0, 0), blur)) for blur in BLURS]
    best, dy, dx = _best_offset(density, candidates, area, REGISTER_SAMPLES[0])
    blurred = candidates[best]
    height, width = density.shape
    rows, cols = max(1, height // REGISTER_WINDOW), max(1, width // REGISTER_WINDOW)
    points = []
    for i in range(rows):
        for j in range(cols):
            window = np.zeros_like(area)
            tile = (
                slice(i * height // rows, (i + 1) * height // rows),
                slice(j * width // cols, (j + 1) * width // cols),
            )
            window[tile] = area[tile]
            if window.sum() < REGISTER_MIN_BARE:
                continue
            if (blurred[tile][area[tile]] > GHOST_SIGNAL).sum() < REGISTER_MIN_GHOST:
                continue
            _, wy, wx = _best_offset(density, [blurred], window, REGISTER_SAMPLES[1])
            if max(abs(wy), abs(wx)) < MAX_SHIFT - 0.5:  # not stopped at the search's edge
                row = (tile[0].start + tile[0].stop) / 2
                column = (tile[1].start + tile[1].stop) / 2
                points.append((row, column, wy, wx))
    matrix = np.array([[1, 0, dx], [0, 1, dy]], np.float64)
    if len(points) >= 3:
        matrix = _affine(np.asarray(points))
    middle = np.array([width / 2, height / 2, 1])
    offset = matrix @ middle - middle[:2]
    rotation = float(np.degrees(np.arctan2(matrix[1, 0], matrix[0, 0])))
    return _Registration(
        BLURS[best],
        _f32(matrix),
        {
            "blur_px": BLURS[best],
            "offset_px": [round(float(offset[1]), 2), round(float(offset[0]), 2)],
            "rotation_deg": round(rotation, 3),
            "windows_registered": len(points),
        },
    )


def _affine(points: NDArray[np.float64]) -> NDArray[np.float64]:
    """Affine map through measured window offsets (row, column, row offset, column offset), fitted
    by least squares; windows off by more than a pixel are dropped once and the map refitted."""
    design = np.column_stack([points[:, 1], points[:, 0], np.ones(len(points))])
    keep = np.ones(len(points), bool)
    for _ in range(2):
        fit_x, *_ = np.linalg.lstsq(design[keep], points[keep, 3], rcond=None)
        fit_y, *_ = np.linalg.lstsq(design[keep], points[keep, 2], rcond=None)
        miss = np.hypot(design @ fit_x - points[:, 3], design @ fit_y - points[:, 2])
        if (miss <= 1).sum() < 3:
            break
        keep = miss <= 1
    # Each pixel (x, y) reads the other side at (x + dx(x, y), y + dy(x, y)).
    return np.array(
        [[1 + fit_x[0], fit_x[1], fit_x[2]], [fit_y[0], 1 + fit_y[1], fit_y[2]]], np.float64
    )


def _best_offset(
    density: Floats, candidates: list[Floats], area: Mask, samples: int
) -> tuple[int, float, float]:
    """Which candidate (the other side under different blurs), moved by which offset (rows,
    columns), best explains the density on `area`; the offset is refined between whole pixels."""
    height, width = density.shape
    reach = MAX_SHIFT
    rows, cols = np.nonzero(area[reach : height - reach, reach : width - reach])
    pick = np.linspace(0, len(rows) - 1, min(samples, len(rows))).astype(int)
    rows, cols = rows[pick] + reach, cols[pick] + reach
    target = density[rows, cols] - density[rows, cols].mean()
    errors = np.empty((len(candidates), 2 * reach + 1, 2 * reach + 1))
    for b, candidate in enumerate(candidates):
        for dy in range(-reach, reach + 1):
            for dx in range(-reach, reach + 1):
                ghost = candidate[rows + dy, cols + dx]
                ghost = ghost - ghost.mean()
                gain = float(ghost @ target) / max(float(ghost @ ghost), 1e-9)
                error = float(np.mean((target - gain * ghost) ** 2))
                errors[b, dy + reach, dx + reach] = error
    best = int(errors.reshape(len(candidates), -1).min(axis=1).argmin())
    surface = errors[best]
    i, j = np.unravel_index(int(surface.argmin()), surface.shape)
    return (
        best,
        i - reach + _vertex(surface[i - 1 : i + 2, j]),
        j - reach + _vertex(surface[i, j - 1 : j + 2]),
    )


def _vertex(three: NDArray[np.float64]) -> float:
    """Where a parabola through three equally spaced errors bottoms out, relative to the middle."""
    if len(three) < 3:
        return 0.0
    curve = three[0] - 2 * three[1] + three[2]
    return 0.0 if curve <= 0 else float(0.5 * (three[0] - three[2]) / curve)


def _placed(image: Floats, matrix: Floats) -> Floats:
    """`image` resampled so that each pixel reads the point `matrix` maps it to."""
    return _f32(
        cv2.warpAffine(
            image,
            matrix,
            (image.shape[1], image.shape[0]),
            flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
            borderMode=cv2.BORDER_REPLICATE,
        )
    )


def _strength(density: Floats, ghost: Floats, area: Mask) -> tuple[Floats, list[float]]:
    """Show-through strength at each pixel, fitted per tile and interpolated between tile
    centers, with the strengths of the tiles that could be fitted."""
    height, width = density.shape
    rows, cols = max(1, round(height / TILE)), max(1, round(width / TILE))
    grid = np.full((rows, cols), np.nan, np.float32)
    for i in range(rows):
        for j in range(cols):
            tile = (
                slice(i * height // rows, (i + 1) * height // rows),
                slice(j * width // cols, (j + 1) * width // cols),
            )
            inside = area[tile]
            ghost_values, values = ghost[tile][inside], density[tile][inside]
            if (
                len(values) >= TILE_MIN_BARE
                and (ghost_values > GHOST_SIGNAL).sum() >= TILE_MIN_GHOST
            ):
                grid[i, j] = _slope(ghost_values, values)
    fitted = [float(v) for v in grid[np.isfinite(grid)]]
    typical = float(np.median(fitted)) if fitted else 0.0
    grid = np.clip(np.where(np.isfinite(grid), grid, typical), 0, 2 * typical)
    return _f32(cv2.resize(grid, (width, height), interpolation=cv2.INTER_LINEAR)), fitted


def _slope(ghost: Floats, density: Floats) -> float:
    """Least-squares slope of density on ghost with an intercept (the local paper and any pale
    fill). Marks of this side that are fainter than PRINT_DENSITY sit well above the line, so
    they are dropped and the line refitted."""
    design = np.stack([ghost, np.ones_like(ghost)], axis=1)
    keep = np.ones(len(ghost), bool)
    for _ in range(2):
        (slope, intercept), *_ = np.linalg.lstsq(design[keep], density[keep], rcond=None)
        residual = density - (slope * ghost + intercept)
        keep = residual <= 3 * _spread(residual[keep])
    return float(slope)


def _grain(tone: Floats, bare: Mask) -> tuple[float, Floats]:
    """The bare paper's typical tone, and its grain width around each pixel, measured per tile:
    grain is coarser where the other side's print showed through, so one width for the whole
    side would leave specks there. A tile's width stays between one and LOCAL_GRAIN times the
    side's, so a pale textured fill filling a tile cannot pass for coarse paper and turn white.
    The typical tone is the side's: a tile's median could be such a fill's tone."""
    height, width = tone.shape
    rows, cols = max(1, round(height / TILE)), max(1, round(width / TILE))
    values = tone[bare][::SAMPLE_STEP]
    paper = float(np.median(values)) if values.size else 0.0
    side_grain = max(_spread(values), MIN_GRAIN) if values.size else MIN_GRAIN
    grain = np.full((rows, cols), side_grain, np.float32)
    for i in range(rows):
        for j in range(cols):
            tile = (
                slice(i * height // rows, (i + 1) * height // rows),
                slice(j * width // cols, (j + 1) * width // cols),
            )
            local = tone[tile][bare[tile]]
            if local.size >= TILE_MIN_BARE:
                grain[i, j] = np.clip(_spread(local), side_grain, LOCAL_GRAIN * side_grain)
    return paper, _f32(cv2.resize(grain, (width, height), interpolation=cv2.INTER_LINEAR))


def _spread(values: Floats) -> float:
    """Standard deviation estimated from the median absolute deviation, unmoved by outliers."""
    return float(1.4826 * np.median(np.abs(values - np.median(values))))


def _changed_pct(before: Image, after: Image, inside: Mask) -> float:
    """Share of the paper that a step lightened by at least CHANGED_LEVELS in some channel."""
    lightened = cv2.subtract(after, before).max(axis=2) >= CHANGED_LEVELS
    return round(100 * float(lightened[inside].mean()), 3)


def _density(brightness: Floats) -> Floats:
    """Optical density of a brightness relative to the paper (1 is paper, 0.1 is density 1)."""
    return _f32(cv2.log(brightness) * np.float32(-1 / np.log(10)))


def _brightness(density: MatLike) -> Floats:
    scaled = np.ascontiguousarray(density, np.float32) * np.float32(-np.log(10))
    return _f32(cv2.exp(scaled))


def _levels(density: MatLike) -> Image:
    """8-bit tones of a density, paper (density 0) at 255."""
    return _u8(cv2.convertScaleAbs(_brightness(density), alpha=255))


def _within(shape: tuple[int, ...], region: Region) -> Mask:
    mask = np.zeros(shape[:2], bool)
    mask[region] = True
    return mask


def _local_paper(channel: Image, level: float) -> Floats:
    """Paper brightness around each pixel: the brightest tone within about 0.8 inch, smoothed."""
    small = cv2.medianBlur(
        cv2.resize(channel, None, fx=0.125, fy=0.125, interpolation=cv2.INTER_AREA), 3
    )
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (31, 31))
    envelope = cv2.GaussianBlur(cv2.dilate(small, kernel), (0, 0), 8).astype(np.float32)
    envelope = np.clip(envelope, max(level - ENVELOPE_FLOOR, 1), max(level, 1))
    return _f32(
        cv2.resize(envelope, (channel.shape[1], channel.shape[0]), interpolation=cv2.INTER_LINEAR)
    )


def _u8(array: MatLike) -> Image:
    """OpenCV results as the 8-bit image type they are; OpenCV's stubs leave them generic."""
    return np.asarray(array, dtype=np.uint8)


def _f32(array: MatLike) -> Floats:
    return np.asarray(array, dtype=np.float32)
