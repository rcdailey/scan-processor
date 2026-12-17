"""Durable storage of received batches and their processing state.

Each batch lives in `<root>/<id>/` with the uploaded `scan.pdf` and a `state.json`. Every write
is atomic (temporary file, fsync, rename), so a crash leaves either the old or the new state and
never a partial file. A batch is confirmed to the uploader only after its directory exists, which
makes the Pi's delete-after-confirm safe.

States move forward in this order: received, prepared, planned, filing, reported. Any state can
move to failed. A reported batch keeps its diagnostic record for 90 days (see `finish`). On start,
a failed batch returns to the state it failed in, keeping its completed steps, so a fixed build
retries it without repeating uploads.
"""

import asyncio
import hashlib
import json
import os
import re
import shutil
import tempfile
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import BinaryIO

BATCH_ID = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}$")
MAX_UPLOAD_BYTES = 500 * 1024 * 1024
RETENTION_DAYS = 90
# Work files that only exist to produce the kept ones; each is rebuilt by rerunning a step.
INTERMEDIATE = ("raw", "assembled.pdf", "ocr.pdf", "ocr.txt", "documents")


class State(StrEnum):
    RECEIVED = "received"
    PREPARED = "prepared"
    PLANNED = "planned"
    FILING = "filing"
    REPORTED = "reported"
    FAILED = "failed"


class Received(StrEnum):
    CREATED = "created"
    ALREADY_STORED = "already-stored"
    CONFLICT = "conflict"


class UploadRejected(Exception):
    """The upload is not a storable batch; `reason` is safe to return to the uploader."""

    def __init__(self, reason: str, too_large: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.too_large = too_large


@dataclass
class BatchState:
    id: str
    sha256: str
    received_at: str
    state: State = State.RECEIVED
    failure: str | None = None
    failed_in: State | None = None
    completed_steps: list[str] = field(default_factory=list)
    delays: list[str] = field(default_factory=list)
    finished_at: str | None = None

    @classmethod
    def from_json(cls, text: str) -> BatchState:
        data = json.loads(text)
        data["state"] = State(data["state"])
        if data.get("failed_in"):
            data["failed_in"] = State(data["failed_in"])
        return cls(**data)

    def fail(self, reason: str) -> None:
        self.failed_in = self.state
        self.state = State.FAILED
        self.failure = reason

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


def _fsync_dir(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _flush_and_sync(file: BinaryIO) -> None:
    file.flush()
    os.fsync(file.fileno())


def _write_atomic(path: Path, data: str) -> None:
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp.flush()
        os.fsync(tmp.fileno())
    Path(tmp.name).replace(path)
    _fsync_dir(path.parent)


class BatchStore:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._incoming = root / ".incoming"
        # Anything left here is an upload interrupted before it was confirmed; the Pi still has it.
        shutil.rmtree(self._incoming, ignore_errors=True)
        self._incoming.mkdir(parents=True)
        self._commit_lock = asyncio.Lock()

    def batch_dir(self, batch_id: str) -> Path:
        return self.root / batch_id

    def scan_path(self, batch_id: str) -> Path:
        return self.batch_dir(batch_id) / "scan.pdf"

    async def receive(self, batch_id: str, body: AsyncIterator[bytes]) -> Received:
        """Store an uploaded batch; repeating an identical upload is harmless."""
        if not BATCH_ID.match(batch_id):
            raise UploadRejected("batch id must look like 2026-01-31_235959")

        staging = await asyncio.to_thread(tempfile.mkdtemp, dir=self._incoming)
        try:
            sha256 = await self._stream_to(Path(staging) / "scan.pdf", body)
            async with self._commit_lock:
                return await asyncio.to_thread(self._commit, batch_id, Path(staging), sha256)
        finally:
            await asyncio.to_thread(shutil.rmtree, staging, ignore_errors=True)

    async def _stream_to(self, target: Path, body: AsyncIterator[bytes]) -> str:
        digest = hashlib.sha256()
        size = 0
        out = await asyncio.to_thread(target.open, "wb")
        try:
            async for chunk in body:
                if size == 0 and chunk and not chunk.startswith(b"%PDF-"):
                    raise UploadRejected("body is not a PDF")
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise UploadRejected("upload is larger than 500 MiB", too_large=True)
                digest.update(chunk)
                await asyncio.to_thread(out.write, chunk)
            await asyncio.to_thread(_flush_and_sync, out)
        finally:
            await asyncio.to_thread(out.close)
        if size == 0:
            raise UploadRejected("body is empty")
        return digest.hexdigest()

    def _commit(self, batch_id: str, staging: Path, sha256: str) -> Received:
        existing = self.load(batch_id)
        if existing is not None:
            return Received.ALREADY_STORED if existing.sha256 == sha256 else Received.CONFLICT
        state = BatchState(id=batch_id, sha256=sha256, received_at=datetime.now(UTC).isoformat())
        _write_atomic(staging / "state.json", state.to_json())
        staging.rename(self.batch_dir(batch_id))
        _fsync_dir(self.root)
        return Received.CREATED

    def load(self, batch_id: str) -> BatchState | None:
        path = self.batch_dir(batch_id) / "state.json"
        if not path.exists():
            return None
        return BatchState.from_json(path.read_text())

    def save(self, state: BatchState) -> None:
        _write_atomic(self.batch_dir(state.id) / "state.json", state.to_json())

    def finish(self, state: BatchState) -> None:
        """Mark a batch reported, keeping its diagnostic record and dropping intermediate files.

        The record (the original scan, the cleaned pages and their text, every agent run, and
        the filing plan) stays for `RETENTION_DAYS` to debug, replay, and evaluate filings, and
        to revisit the original after a processing error. The kept state also makes a late retry
        of the same upload return `ALREADY_STORED` instead of processing the batch again.
        """
        state.state = State.REPORTED
        state.finished_at = datetime.now(UTC).isoformat()
        self.save(state)
        work = self.batch_dir(state.id) / "work"
        for name in INTERMEDIATE:
            path = work / name
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)

    def prune_finished(self) -> None:
        """Delete reported batches whose record is older than `RETENTION_DAYS`."""
        cutoff = datetime.now(UTC) - timedelta(days=RETENTION_DAYS)
        for state in self._all():
            finished = state.finished_at and datetime.fromisoformat(state.finished_at)
            if state.state is State.REPORTED and finished and finished < cutoff:
                shutil.rmtree(self.batch_dir(state.id))

    def _all(self) -> list[BatchState]:
        states = (
            self.load(path.name)
            for path in sorted(self.root.iterdir())
            if not path.name.startswith(".")
        )
        return [s for s in states if s is not None]

    def pending(self) -> list[BatchState]:
        """Batches still to process, oldest first."""
        return [s for s in self._all() if s.state is not State.REPORTED]

    def requeue_failed(self) -> list[str]:
        """Resume failed batches where they failed; called once at start so a new build retries."""
        requeued = []
        for state in self.pending():
            if state.state is State.FAILED:
                state.state = state.failed_in or State.RECEIVED
                state.failed_in = None
                state.failure = None
                self.save(state)
                requeued.append(state.id)
        return requeued
