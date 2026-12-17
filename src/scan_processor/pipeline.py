"""The batch worker: takes each received batch through cleanup, planning, filing, and report.

Batches run one at a time, oldest first. Each state change is saved before the next step, so a
restart resumes where the batch stopped. Waiting is not failing: a usage limit on the Claude
subscription, OpenCloud being down, or the mail relay being down make the batch wait and retry,
and the report lists the delay. Anything else fails the batch, sends a "needs attention" email,
and leaves it on disk for the next restart.

Known gap: a crash between sending the report and recording it sends the report again on restart.
"""

import asyncio
import logging
import smtplib
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Protocol

from scan_processor import pages, plan, report
from scan_processor.agent import Proposer, UsageLimited
from scan_processor.batches import BatchState, BatchStore, State
from scan_processor.filer import OpenCloudUnavailable, split_documents
from scan_processor.index import DocumentIndex
from scan_processor.pages import PreparedBatch

log = logging.getLogger(__name__)

UNKNOWN_RESET_WAIT = 30 * 60
RESET_MARGIN = 60
MAX_BACKOFF = 15 * 60


def next_record(work: Path, kind: str = "attempt") -> Path:
    """A new directory for one agent run's record: `agent/attempt-1`, `agent/attempt-2`, ..."""
    runs = work / "agent"
    number = 1 + sum(1 for p in runs.glob(f"{kind}-*")) if runs.is_dir() else 1
    return runs / f"{kind}-{number}"


class Fresh(Protocol):
    async def wait_fresh(self) -> None: ...


class Files(Protocol):
    async def file(
        self,
        plan: plan.FilingPlan,
        files: list[Path],
        state: BatchState,
        save: Callable[[BatchState], None],
    ) -> None: ...

    async def links(self, paths: list[str]) -> dict[str, str]: ...


class Worker:
    def __init__(
        self,
        store: BatchStore,
        mirror: Fresh,
        mirror_dir: Path,
        index: DocumentIndex,
        propose: Proposer,
        filer: Files,
        send: Callable[[EmailMessage], None],
        wake: asyncio.Event,
        build: str,
    ) -> None:
        self._build = build
        self._store = store
        self._mirror = mirror
        self._mirror_dir = mirror_dir
        self._index = index
        self._propose = propose
        self._filer = filer
        self._send = send
        self._wake = wake

    async def run(self) -> None:
        requeued = self._store.requeue_failed()
        if requeued:
            log.info("retrying failed batches %s", ", ".join(requeued))
        self._store.prune_finished()
        while True:
            self._wake.clear()
            for state in self._store.pending():
                if state.state is not State.FAILED:
                    await self.process(state)
            await self._wake.wait()

    async def process(self, state: BatchState) -> None:
        log.info("processing batch %s from %s", state.id, state.state)
        try:
            await self._advance(state)
        except Exception as error:
            log.exception("batch %s failed", state.id)
            state.fail(f"{type(error).__name__}: {error}")
            self._store.save(state)
            await self._mail(state, report.failure_report(state, self._build))

    async def _advance(self, state: BatchState) -> None:
        work = self._store.batch_dir(state.id) / "work"
        if state.state is State.RECEIVED:
            await pages.prepare_in_process(self._store.scan_path(state.id), work)
            self._save(state, State.PREPARED)
        batch = PreparedBatch.load(work / "pages.json")

        if state.state is State.PREPARED:
            filing_plan = await self._plan(state, batch, work)
            filing_plan.save(work / "plan.json")
            self._save(state, State.PLANNED)
        filing_plan = plan.FilingPlan.load(work / "plan.json")

        if state.state is State.PLANNED:
            self._save(state, State.FILING)
        if filing_plan.documents:
            files = await asyncio.to_thread(
                split_documents, work / "prepared.pdf", filing_plan, work / "documents"
            )
            await self._patiently(
                state,
                "OpenCloud",
                (OpenCloudUnavailable,),
                lambda: self._filer.file(filing_plan, files, state, self._store.save),
            )

        links = await self._links(filing_plan)
        await self._mail(state, report.filed_report(state, batch, filing_plan, self._build, links))
        self._store.finish(state)
        log.info("batch %s filed and reported", state.id)

    async def _plan(self, state: BatchState, batch: PreparedBatch, work: Path) -> plan.FilingPlan:
        if not batch.pages:
            nothing: dict[str, Any] = {"documents": [], "dropped": [], "notes": []}
            return plan.validate(nothing, batch, self._mirror_dir)
        await self._mirror.wait_fresh()
        await self._index.refresh()

        proposal = await self._wait_for_usage(state, batch, work, None)
        try:
            return plan.validate(proposal, batch, self._mirror_dir)
        except plan.PlanError as error:
            # One retry with the problem explained; a second bad proposal fails the batch.
            proposal = await self._wait_for_usage(state, batch, work, str(error))
            return plan.validate(proposal, batch, self._mirror_dir)

    async def _wait_for_usage(
        self, state: BatchState, batch: PreparedBatch, work: Path, feedback: str | None
    ) -> dict[str, Any]:
        while True:
            try:
                return await self._propose(batch, work, feedback, next_record(work))
            except UsageLimited as limited:
                wait = (
                    max(limited.resets_at - time.time(), 0) + RESET_MARGIN
                    if limited.resets_at
                    else UNKNOWN_RESET_WAIT
                )
                self._delay(state, f"Claude usage limit reached; waited {wait / 60:.0f} minutes")
                await asyncio.sleep(wait)

    async def _patiently(
        self,
        state: BatchState,
        what: str,
        transient: tuple[type[Exception], ...],
        action: Callable[[], Awaitable[None]],
    ) -> None:
        """Run `action`, waiting out `transient` errors with growing pauses."""
        backoff, noted = 60.0, False
        while True:
            try:
                await action()
                return
            except transient as error:
                if not noted:
                    self._delay(state, f"{what} was unavailable ({error}); retried until back")
                    noted = True
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, MAX_BACKOFF)

    async def _links(self, filing_plan: plan.FilingPlan) -> dict[str, str]:
        """Links for the report. They are a convenience: without them the report still goes out."""
        try:
            return await self._filer.links([d.path for d in filing_plan.documents])
        except OpenCloudUnavailable as error:
            log.warning("sending the report without links: %s", error)
            return {}

    async def _mail(self, state: BatchState, message: EmailMessage) -> None:
        await self._patiently(
            state,
            "the mail relay",
            (smtplib.SMTPException, OSError),
            lambda: asyncio.to_thread(self._send, message),
        )

    def _delay(self, state: BatchState, text: str) -> None:
        stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
        state.delays.append(f"{stamp}: {text}")
        self._store.save(state)

    def _save(self, state: BatchState, new: State) -> None:
        state.state = new
        self._store.save(state)
