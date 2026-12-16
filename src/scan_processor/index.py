"""Text index of filed documents, used to find duplicates of newly scanned pages.

The index holds the text of every document in the mirror's areas. Files with no text layer are
OCR'd once, for the index only; the filed files never change. Entries are keyed by path, size,
and modification time, so a refresh reads only new or changed files and drops removed ones.

Comparison uses word shingles (runs of three words): a scanned page is a candidate duplicate of a
filed document when most of the page's shingles also occur in that document. The agent makes the
final call on each candidate.

Ceiling: text comes from the first 20 pages of a file (OCR from the first 10), so a rescan of a
later page of a very long document is not matched. Raise the limits if that turns up.
"""

import asyncio
import hashlib
import json
import logging
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

import numpy as np
import ocrmypdf
import pypdfium2
from numpy.typing import NDArray

from scan_processor.standard import AREAS

log = logging.getLogger(__name__)

TEXT_PAGES = 20
OCR_PAGES = "1-10"
MIN_TEXT_CHARS = 50
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
DOCUMENT_SUFFIXES = {".pdf", *IMAGE_SUFFIXES}
CANDIDATE_CONTAINMENT = 0.5
MIN_PAGE_SHINGLES = 20
SAVE_EVERY = 25


class Entry(TypedDict):
    size: int
    mtime: float
    text: str


@dataclass
class Candidate:
    path: str
    containment: float


def shingles(text: str) -> NDArray[np.int64]:
    words = re.findall(r"[a-z0-9]{2,}", text.lower())
    hashes = {
        int.from_bytes(
            hashlib.blake2b(" ".join(words[i : i + 3]).encode(), digest_size=8).digest(),
            "big",
            signed=True,
        )
        for i in range(len(words) - 2)
    }
    return np.array(sorted(hashes), dtype=np.int64)


def is_indexed_path(relative: Path) -> bool:
    """Documents inside areas, excluding what the standard tells a filing agent to ignore."""
    parts = relative.parts
    return (
        len(parts) >= 2
        and parts[0] in AREAS
        and not any(part.startswith(".") for part in parts)
        and relative.suffix.lower() in DOCUMENT_SUFFIXES
    )


def extract_text(path: Path) -> str:
    text = ""
    if path.suffix.lower() == ".pdf":
        document = pypdfium2.PdfDocument(path)
        try:
            text = "\n".join(
                document[i].get_textpage().get_text_range()
                for i in range(min(len(document), TEXT_PAGES))
            )
        finally:
            document.close()
        if len(text.strip()) >= MIN_TEXT_CHARS:
            return text
        return _ocr_pdf(path)
    tesseract = shutil.which("tesseract")
    if tesseract is None:
        raise FileNotFoundError("tesseract is not installed")
    result = subprocess.run(  # noqa: S603 (fixed program; the path comes from our own mirror)
        [tesseract, str(path), "stdout"], capture_output=True, text=True, check=False
    )
    return result.stdout


def _ocr_pdf(path: Path) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        sidecar = Path(tmp) / "text.txt"
        ocrmypdf.ocr(
            path,
            Path(tmp) / "out.pdf",
            language=["eng"],
            pages=OCR_PAGES,
            skip_text=True,
            rotate_pages=True,
            sidecar=sidecar,
            optimize=0,
            output_type="pdf",
            progress_bar=False,
        )
        return sidecar.read_text()


class DocumentIndex:
    def __init__(self, mirror: Path, store: Path) -> None:
        self._mirror = mirror
        self._file = store / "entries.json"
        store.mkdir(parents=True, exist_ok=True)
        self._entries: dict[str, Entry] = {}
        if self._file.exists():
            self._entries = json.loads(self._file.read_text())
        self._shingles: dict[str, NDArray[np.int64]] = {
            path: shingles(entry["text"]) for path, entry in self._entries.items()
        }
        self._lock = asyncio.Lock()
        self.ready = asyncio.Event()

    async def refresh(self) -> None:
        """Bring the index in line with the mirror; sets `ready` after the first full pass."""
        async with self._lock:
            await asyncio.to_thread(self._refresh)
        self.ready.set()

    def _refresh(self) -> None:
        present: dict[str, tuple[int, float]] = {}
        for path in self._mirror.rglob("*"):
            relative = path.relative_to(self._mirror)
            if path.is_file() and is_indexed_path(relative):
                stat = path.stat()
                present[relative.as_posix()] = (stat.st_size, stat.st_mtime)

        for gone in set(self._entries) - set(present):
            del self._entries[gone]
            del self._shingles[gone]

        pending = 0
        for key, (size, mtime) in sorted(present.items()):
            entry = self._entries.get(key)
            if entry and entry["size"] == size and entry["mtime"] == mtime:
                continue
            try:
                text = extract_text(self._mirror / key)
            except Exception:  # one unreadable file must not stop indexing the rest
                log.warning("could not read %s for the index", key, exc_info=True)
                text = ""
            self._entries[key] = Entry(size=size, mtime=mtime, text=text)
            self._shingles[key] = shingles(text)
            pending += 1
            if pending % SAVE_EVERY == 0:
                self._save()
        self._save()

    def _save(self) -> None:
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._entries))
        tmp.replace(self._file)

    def candidates(self, text: str, limit: int = 5) -> list[Candidate]:
        """Filed documents that contain most of `text`, best first."""
        page = shingles(text)
        if len(page) < MIN_PAGE_SHINGLES:
            return []
        found = []
        for path, document in self._shingles.items():
            if len(document) == 0:
                continue
            containment = float(np.isin(page, document, assume_unique=True).mean())
            if containment >= CANDIDATE_CONTAINMENT:
                found.append(Candidate(path, round(containment, 2)))
        found.sort(key=lambda c: c.containment, reverse=True)
        return found[:limit]
