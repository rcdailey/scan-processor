"""The HTTP service and the background work it hosts."""

import asyncio
import hmac
import logging

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse, Response
from starlette.routing import Route

from scan_processor.batches import BatchStore, Received, UploadRejected
from scan_processor.settings import Settings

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


def create_app(intake: Intake) -> Starlette:
    return Starlette(
        routes=[
            Route("/healthz", healthz),
            Route("/batches/{batch_id}", intake.put_batch, methods=["PUT"]),
        ]
    )


def run(settings: Settings, host: str, port: int) -> None:
    store = BatchStore(settings.batches_dir)
    intake = Intake(store, settings.upload_token)
    uvicorn.run(create_app(intake), host=host, port=port, log_level="info")
