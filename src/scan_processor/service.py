"""The HTTP service and the background work it hosts."""

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from scan_processor.settings import Settings


async def healthz(_: Request) -> PlainTextResponse:
    return PlainTextResponse("ok")


def create_app(settings: Settings) -> Starlette:
    return Starlette(routes=[Route("/healthz", healthz)])


def run(settings: Settings, host: str, port: int) -> None:
    uvicorn.run(create_app(settings), host=host, port=port, log_level="info")
