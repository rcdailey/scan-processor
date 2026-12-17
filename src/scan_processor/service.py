"""The HTTP service and the background work it hosts."""

import asyncio
import hmac
import logging
import os
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from scan_processor import agent
from scan_processor.batches import BatchStore, Received, UploadRejected
from scan_processor.filer import Filer
from scan_processor.index import DocumentIndex
from scan_processor.mirror import Mirror
from scan_processor.pi_deploy import PiDeployer
from scan_processor.pipeline import Worker
from scan_processor.report import Mailer
from scan_processor.settings import Settings, share_dir

log = logging.getLogger(__name__)


class Intake:
    """Receives uploads and wakes the batch worker."""

    def __init__(self, store: BatchStore, upload_token: str) -> None:
        self.store = store
        self.wake = asyncio.Event()
        self._expected = f"Bearer {upload_token}".encode()

    async def put_batch(self, request: Request) -> Response:
        given = request.headers.get("authorization", "").encode()
        if not hmac.compare_digest(given, self._expected):
            return PlainTextResponse("unauthorized\n", status_code=401)

        batch_id = request.path_params["batch_id"]
        try:
            received = await self.store.receive(batch_id, request.stream())
        except UploadRejected as rejected:
            status = 413 if rejected.too_large else 400
            return PlainTextResponse(f"{rejected.reason}\n", status_code=status)

        match received:
            case Received.CREATED:
                log.info("received batch %s", batch_id)
                self.wake.set()
                return PlainTextResponse("stored\n", status_code=201)
            case Received.ALREADY_STORED:
                return PlainTextResponse("already stored\n", status_code=200)
            case Received.CONFLICT:
                return PlainTextResponse(
                    "a different batch with this id is already stored\n", status_code=409
                )


async def healthz(_: Request) -> PlainTextResponse:
    return PlainTextResponse("ok\n")


def _not_health_check(record: logging.LogRecord) -> bool:
    """Keeps the kubelet's probe, every few seconds, out of uvicorn's access log."""
    # uvicorn's access record arguments: client, method, path, HTTP version, status.
    return not (isinstance(record.args, tuple) and record.args[2:3] == ("/healthz",))


Background = Callable[[], Coroutine[Any, Any, None]]


def create_app(intake: Intake, background: list[Background] | None = None) -> Starlette:
    """The HTTP app; `background` tasks run for the app's lifetime and stop it if one fails."""

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        tasks = [asyncio.create_task(task()) for task in background or []]
        for task in tasks:
            task.add_done_callback(_stop_on_failure)
        yield
        for task in tasks:
            task.cancel()

    return Starlette(
        routes=[
            Route("/healthz", healthz),
            Route("/batches/{batch_id}", intake.put_batch, methods=["PUT"]),
        ],
        lifespan=lifespan,
    )


def _stop_on_failure(task: asyncio.Task[None]) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.critical("background task failed; exiting", exc_info=task.exception())
        os._exit(1)  # let the container restart rather than run half the service


def run(settings: Settings, host: str, port: int) -> None:
    store = BatchStore(settings.batches_dir)
    intake = Intake(store, settings.upload_token)
    mirror = Mirror(
        settings.opencloud_url,
        settings.opencloud_space_id,
        settings.opencloud_user,
        settings.opencloud_app_token,
        settings.documents_dir,
    )
    index = DocumentIndex(settings.documents_dir, settings.index_dir)
    filer = Filer(settings.space_dav_url, settings.opencloud_user, settings.opencloud_app_token)
    mailer = Mailer(
        settings.smtp_host, settings.smtp_port, settings.report_from, settings.report_to
    )

    worker = Worker(
        store,
        mirror,
        settings.documents_dir,
        index,
        agent.proposer(settings, index),
        filer,
        mailer.send,
        intake.wake,
        settings.pi_bundle_version,
    )

    async def build_index() -> None:
        """Index the tree once at start; batches wait for this before planning."""
        await mirror.wait_fresh()
        await index.refresh()

    pi = PiDeployer(settings, share_dir() / "pi")
    app = create_app(intake, [mirror.run, build_index, worker.run, pi.run])
    logging.getLogger("uvicorn.access").addFilter(_not_health_check)
    uvicorn.run(app, host=host, port=port, log_level="info")
