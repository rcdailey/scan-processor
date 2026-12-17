"""A batch goes from cleaned pages to report, waits out usage limits, and fails loudly otherwise.

Claude, OpenCloud, and page cleanup are replaced here: each has its own tests, and these tests
cover the worker's order of steps, waiting, and reporting. Batches start already cleaned.
"""

import asyncio
import time
from collections.abc import Callable
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pikepdf
import pytest
from scans import LETTER, RECEIPT, text_pdf

from scan_processor import pipeline
from scan_processor.agent import AgentFailed, UsageLimited
from scan_processor.batches import BatchState, BatchStore, State
from scan_processor.index import DocumentIndex
from scan_processor.pages import DroppedPage, KeptPage, PreparedBatch
from scan_processor.plan import FilingPlan

BATCH = "2026-12-10_182400"


def prepared(store: BatchStore) -> None:
    """Leave the received batch as page cleanup would: two pages kept, one blank side dropped."""
    work = store.batch_dir(BATCH) / "work"
    pdf = pikepdf.new()
    for number, lines in enumerate((LETTER, RECEIPT)):
        with pikepdf.open(text_pdf(work / f"source-{number}.pdf", lines)) as source:
            pdf.pages.extend(source.pages)
    pdf.save(work / "prepared.pdf")
    PreparedBatch(
        pages=[
            KeptPage(1, 1, "front", "\n".join(LETTER)),
            KeptPage(2, 2, "front", "\n".join(RECEIPT)),
        ],
        dropped=[DroppedPage(1, "back", "blank", "no marks found")],
    ).save(work / "pages.json")
    state = store.load(BATCH)
    assert state is not None
    state.state = State.PREPARED
    store.save(state)


class FreshMirror:
    async def wait_fresh(self) -> None:
        return None


class RecordingFiler:
    def __init__(self) -> None:
        self.filed: list[str] = []

    async def file(
        self,
        plan: FilingPlan,
        files: list[Path],
        state: BatchState,
        save: Callable[[BatchState], None],
    ) -> None:
        self.filed += [d.path for d in plan.documents]

    async def links(self, paths: list[str]) -> dict[str, str]:
        return {path: f"https://cloud.test/f/{number}" for number, path in enumerate(paths)}


def proposal() -> dict[str, Any]:
    return {
        "documents": [
            {
                "pages": [1],
                "folder": "Home/120 Oak St",
                "name": "2024-03-15 Riverside Water - Water Bill.pdf",
                "dispute_copies": [],
                "decisions": ["used the statement date"],
            },
            {
                "pages": [2],
                "folder": "Home",
                "name": "2024-06-02 Corner Hardware - Receipt.pdf",
                "dispute_copies": [],
                "decisions": [],
            },
        ],
        "dropped": [],
        "notes": [],
    }


async def run_batch(
    tmp_path: Path, answers: list[dict[str, Any] | Exception]
) -> tuple[BatchStore, list[EmailMessage], RecordingFiler]:
    mirror_dir = tmp_path / "documents"
    (mirror_dir / "Home" / "120 Oak St").mkdir(parents=True)
    store = BatchStore(tmp_path / "batches")
    scan = text_pdf(tmp_path / "scan.pdf", LETTER)

    async def body():  # type: ignore[no-untyped-def]
        yield scan.read_bytes()

    await store.receive(BATCH, body())
    prepared(store)

    async def propose(
        batch: PreparedBatch, work: Path, feedback: str | None, record: Path
    ) -> dict[str, Any]:
        # As the real agent does, with its prompt and transcript.
        await asyncio.to_thread(record.mkdir, parents=True)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    sent: list[EmailMessage] = []
    filer = RecordingFiler()
    worker = pipeline.Worker(
        store,
        FreshMirror(),
        mirror_dir,
        DocumentIndex(mirror_dir, tmp_path / "index"),
        propose,
        filer,
        sent.append,
        asyncio.Event(),
        "0123456789abcdef",
    )
    state = store.load(BATCH)
    assert state is not None
    await worker.process(state)
    return store, sent, filer


async def test_a_batch_is_filed_and_reported_after_waiting_out_the_usage_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(pipeline, "RESET_MARGIN", 0)
    store, sent, filer = await run_batch(tmp_path, [UsageLimited(time.time()), proposal()])

    assert filer.filed == [
        "Home/120 Oak St/2024-03-15 Riverside Water - Water Bill.pdf",
        "Home/2024-06-02 Corner Hardware - Receipt.pdf",
    ]
    [message] = sent
    assert message["Subject"] == "Scan filed: 2 documents"
    plain = message.get_body(("plain",))
    assert plain is not None
    body = plain.get_content()
    assert "used the statement date" in body
    assert "Sheet 1 back\n  Blank" in body
    assert "Claude usage limit reached" in body
    state = store.load(BATCH)
    assert state is not None
    assert state.state is State.REPORTED

    # The reported batch keeps its record: the original scan, cleaned pages, plan, and one
    # record per agent run, including the one cut short by the usage limit.
    batch_dir = store.batch_dir(BATCH)
    assert (batch_dir / "scan.pdf").exists()
    for kept in ("prepared.pdf", "pages.json", "plan.json"):
        assert (batch_dir / "work" / kept).exists(), kept
    runs = sorted(p.name for p in (batch_dir / "work" / "agent").iterdir())
    assert runs == ["attempt-1", "attempt-2"]


async def test_a_batch_the_agent_cannot_plan_needs_attention(tmp_path: Path) -> None:
    store, sent, filer = await run_batch(tmp_path, [AgentFailed("no proposal")])

    assert filer.filed == []
    [message] = sent
    assert message["Subject"].startswith("Scan needs attention: AgentFailed")
    state = store.load(BATCH)
    assert state is not None
    assert state.state is State.FAILED
    assert state.failed_in is State.PREPARED
    assert store.scan_path(BATCH).exists()


async def test_a_second_invalid_proposal_fails_the_batch(tmp_path: Path) -> None:
    incomplete = {**proposal(), "documents": [proposal()["documents"][0]]}
    store, sent, _ = await run_batch(tmp_path, [incomplete, incomplete])

    [message] = sent
    assert "PlanError" in message["Subject"]
    state = store.load(BATCH)
    assert state is not None
    assert state.state is State.FAILED
