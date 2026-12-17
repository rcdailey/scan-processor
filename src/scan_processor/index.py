"""Text index of filed documents, used to find duplicates of newly scanned pages.

The index holds the text of every document in the mirror's areas. Files with no text layer are
OCR'd once, for the index only; the filed files never change. Entries are keyed by path, size,
and modification time, so a refresh reads only new or changed files and drops removed ones.

Comparison uses word shingles (runs of three words): a scanned page is a candidate duplicate of a
filed document when most of the page's shingles also occur in that document. The agent makes the
final call on each candidate. The index lives in SQLite with a shingle-to-document table, so a
lookup is one query rather than a scan of every document.

Ceiling: text comes from the first 20 pages of a file (OCR from the first 10), so a rescan of a
later page of a very long document is not matched. Raise the limits if that turns up.
"""

import asyncio
import hashlib
import logging
import re
import shutil
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import ocrmypdf
import pypdfium2

from scan_processor.standard import AREAS

log = logging.getLogger(__name__)

TEXT_PAGES = 20
OCR_PAGES = 10
# OCRmyPDF runs one job per CPU it sees, which is every CPU of the node, not the pod's share;
# eight parallel jobs exceeded the pod's 4 GiB limit. Indexing is background work, so two.
OCR_JOBS = 2
MIN_TEXT_CHARS = 50
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
DOCUMENT_SUFFIXES = {".pdf", *IMAGE_SUFFIXES}
# OCRmyPDF's note in its text output for pages it did not read because they already had text,
# such as a scanning app's stamp. It is not the document's text.
OCR_SKIPPED = re.compile(r"\[OCR skipped on page\(s\) \d+(?:-\d+)?\]")
CANDIDATE_CONTAINMENT = 0.5
MIN_PAGE_SHINGLES = 20


@dataclass
class Candidate:
    path: str
    containment: float


def shingles(text: str) -> set[int]:
    """Hashes of every run of three words, as signed 64-bit integers SQLite can store."""
    words = re.findall(r"[a-z0-9]{2,}", text.lower())
    return {
        int.from_bytes(
            hashlib.blake2b(" ".join(words[i : i + 3]).encode(), digest_size=8).digest(),
            "big",
            signed=True,
        )
        for i in range(len(words) - 2)
    }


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
            page_count = len(document)
            text = "\n".join(
                document[i].get_textpage().get_text_range()
                for i in range(min(page_count, TEXT_PAGES))
            )
        finally:
            document.close()
        if len(text.strip()) >= MIN_TEXT_CHARS:
            return text
        return _ocr_pdf(path, min(page_count, OCR_PAGES))
    tesseract = shutil.which("tesseract")
    if tesseract is None:
        raise FileNotFoundError("tesseract is not installed")
    result = subprocess.run(  # noqa: S603 (fixed program; the path comes from our own mirror)
        [tesseract, str(path), "stdout"], capture_output=True, text=True, check=False
    )
    return result.stdout


def _ocr_pdf(path: Path, pages: int) -> str:
    with tempfile.TemporaryDirectory() as tmp:
        sidecar = Path(tmp) / "text.txt"
        ocrmypdf.ocr(
            path,
            Path(tmp) / "out.pdf",
            language=["eng"],
            pages=f"1-{pages}",
            jobs=OCR_JOBS,
            skip_text=True,
            rotate_pages=True,
            sidecar=sidecar,
            optimize=0,
            output_type="pdf",
            progress_bar=False,
        )
        return sidecar.read_text()


SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    path TEXT PRIMARY KEY,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    text TEXT NOT NULL
);
-- One row per distinct shingle of a document: an inverted index from shingle to documents.
CREATE TABLE IF NOT EXISTS shingles (
    hash INTEGER NOT NULL,
    path TEXT NOT NULL REFERENCES documents (path) ON DELETE CASCADE,
    PRIMARY KEY (hash, path)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS shingles_by_path ON shingles (path);
"""


class DocumentIndex:
    """The index, stored in SQLite on the data volume.

    Each document is added or replaced in its own transaction, so an interrupted build keeps
    everything indexed so far and resumes with the next file. Refreshes run in a worker thread
    while lookups run on the event loop, so every operation opens its own connection.
    """

    def __init__(self, mirror: Path, store: Path) -> None:
        self._mirror = mirror
        self._database = store / "index.sqlite3"
        store.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)
        self._lock = asyncio.Lock()
        self.ready = asyncio.Event()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self._database, timeout=30)
        db.execute("PRAGMA foreign_keys = ON")
        return db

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

        with closing(self._connect()) as db:
            indexed = {
                path: (size, mtime)
                for path, size, mtime in db.execute("SELECT path, size, mtime FROM documents")
            }
            with db:
                db.executemany(
                    "DELETE FROM documents WHERE path = ?",
                    [(gone,) for gone in indexed.keys() - present.keys()],
                )
            for key, (size, mtime) in sorted(present.items()):
                if indexed.get(key) != (size, mtime):
                    self._index(db, key, size, mtime)

    def _index(self, db: sqlite3.Connection, key: str, size: int, mtime: float) -> None:
        try:
            text = extract_text(self._mirror / key)
        except Exception:  # one unreadable file must not stop indexing the rest
            log.warning("could not read %s for the index", key, exc_info=True)
            text = ""
        with db:
            db.execute("DELETE FROM documents WHERE path = ?", (key,))
            db.execute(
                "INSERT INTO documents (path, size, mtime, text) VALUES (?, ?, ?, ?)",
                (key, size, mtime, text),
            )
            db.executemany(
                "INSERT INTO shingles (hash, path) VALUES (?, ?)",
                [(shingle, key) for shingle in shingles(text)],
            )

    def text(self, path: str) -> str | None:
        """The indexed text of the filed document at `path` (relative to the tree root), or None
        when it is not indexed."""
        with closing(self._connect()) as db:
            row = db.execute("SELECT text FROM documents WHERE path = ?", (path,)).fetchone()
        return None if row is None else OCR_SKIPPED.sub("", str(row[0]))

    def candidates(self, text: str, limit: int = 5) -> list[Candidate]:
        """Filed documents that contain most of `text`, best first."""
        page = shingles(text)
        if len(page) < MIN_PAGE_SHINGLES:
            return []
        with closing(self._connect()) as db:
            db.execute("CREATE TEMP TABLE page (hash INTEGER PRIMARY KEY)")
            db.executemany("INSERT INTO page (hash) VALUES (?)", [(h,) for h in page])
            rows = db.execute(
                """
                SELECT shingles.path, COUNT(*) AS shared
                FROM page JOIN shingles ON shingles.hash = page.hash
                GROUP BY shingles.path
                HAVING shared >= ?
                ORDER BY shared DESC, shingles.path
                LIMIT ?
                """,
                (CANDIDATE_CONTAINMENT * len(page), limit),
            ).fetchall()
        return [Candidate(path, round(shared / len(page), 2)) for path, shared in rows]
